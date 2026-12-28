"""Self V3 outbox relay. A broker receipt alone cannot retire a wake."""

import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from uuid import UUID

from sqlalchemy import select

from app.config import settings
from app.infrastructure.celery_async import check_worker_soft_timeout, run_async_in_worker
from app.infrastructure.database import async_session_factory
from app.modules.astrotype_v2.models import SelfJobV3
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.self_cutover import self_mode
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.llm.providers.deepseek import DeepSeekProvider
from workers.celery_app import app

logger = logging.getLogger(__name__)


def _provider() -> DeepSeekProvider:
    if not (
        settings.LLM_ENABLED
        and settings.LLM_PROVIDER == "deepseek"
        and settings.LLM_API_KEY.strip()
        and settings.LLM_MODEL.strip()
        and settings.LLM_TIMEOUT_SECONDS > 0
    ):
        raise ValueError("self_provider_unavailable")
    return DeepSeekProvider(
        api_key=settings.LLM_API_KEY,
        model=settings.LLM_MODEL,
        timeout_seconds=settings.LLM_TIMEOUT_SECONDS,
        max_retries=0,
    )


async def relay() -> None:
    if not settings.self_v3_write_enabled:
        return
    for _ in range(20):
        async with async_session_factory.begin() as db:
            if await self_mode(db) != "v3_only":
                return
            claim = await AstrotypeV2Repository(db).claim_self_dispatch()
            if claim is None:
                return
            eid, token = claim
            policy = (await db.execute(select(SelfJobV3.policy).filter_by(edition_id=eid))).scalar_one()
            # The global five-minute soft timeout can interrupt a valid edition.
            # The persisted deadline still governs admission of every send.
            soft_limit = int(policy["seconds"]) + settings.LLM_TIMEOUT_SECONDS + 60
        check_worker_soft_timeout()
        try:
            await asyncio.to_thread(
                generate.apply_async,
                args=[str(eid), str(token)],
                retry=False,
                soft_time_limit=soft_limit,
                time_limit=soft_limit + 60,
            )
        except Exception:
            async with async_session_factory.begin() as db:
                await AstrotypeV2Repository(db).requeue_self_job(eid, token=token)
            raise
        # Until the consumer commits a claim (arming its own lease) or settles
        # this exact wake, expiry must recover even a broker-accepted message.


async def consume(eid: UUID, token: UUID) -> None:
    from workers.tasks.self_jobs import run_self_job

    if not settings.self_v3_write_enabled:
        return
    async with async_session_factory() as db:
        if await self_mode(db) != "v3_only":
            return

    paused = False
    gate = asyncio.Lock()

    @asynccontextmanager
    async def admission() -> AsyncIterator[bool]:
        # One shared control-row lock across the separate claim and intent
        # commits. Release before HTTP; in-flight results can still settle.
        nonlocal paused
        async with gate, async_session_factory.begin() as db:
            check_worker_soft_timeout()
            if not settings.self_v3_write_enabled or await self_mode(db) != "v3_only":
                paused = True
            yield not paused

    await run_self_job(eid, Jobs(async_session_factory), _provider(), admission=admission)
    if paused:
        return
    async with async_session_factory.begin() as db:
        await AstrotypeV2Repository(db).ack_self_dispatch(eid, token)


@app.task(name="self_v3.dispatch", ignore_result=True, max_retries=0)  # type: ignore[untyped-decorator]
def dispatch() -> None:
    try:
        run_async_in_worker(relay())
    except Exception:
        logger.warning("self_v3_dispatch_interrupted")


@app.task(name="self_v3.generate", ignore_result=True, max_retries=0)  # type: ignore[untyped-decorator]
def generate(edition_id: str, delivery_token: str) -> None:
    try:
        run_async_in_worker(consume(UUID(edition_id), UUID(delivery_token)))
    except Exception:
        logger.warning("self_v3_generation_interrupted")
