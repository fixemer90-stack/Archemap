"""Drain Self V3 chapter work; an explicit retry map selects one low-level pass."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from contextlib import AbstractAsyncContextManager, nullcontext
from typing import TYPE_CHECKING
from uuid import UUID

import httpx

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2.segment_validation import SelfRefusalError
from app.modules.llm.exceptions import LLMError, LLMInvalidResponseError
from app.modules.llm.providers.deepseek import DeepSeekProvider

# The worker package imports this module during task autodiscovery.
from workers.tasks.self_dispatch import dispatch as dispatch
from workers.tasks.self_dispatch import generate as generate

if TYPE_CHECKING:
    from app.modules.astrotype_v2.self_jobs import Jobs


async def run_self_job(
    edition_id: UUID,
    jobs: Jobs,
    provider: DeepSeekProvider,
    *,
    retry_after: dict[str, UUID] | None = None,
    admission: Callable[[], AbstractAsyncContextManager[bool]] = lambda: nullcontext(True),
) -> None:
    from app.modules.astrotype_v2.self_jobs import capture_self_usage

    retries = dict(retry_after or {})
    policy, missing = await jobs.prepare(edition_id)
    if provider.max_retries != 0 or provider.model_name != policy["model"]:
        raise ValueError("self_provider_policy")

    sent = False

    async def execute(key: str) -> bool:
        nonlocal sent
        async with admission() as allowed:
            if not allowed:
                return False
            token = await jobs.claim(edition_id, key, retry_after=retries.get(key), automatic=retry_after is None)
            if token is None:
                return False
            request = await jobs.intent(edition_id, key, token)
        if request is None:
            return False
        sent = True
        with capture_self_usage(token):
            return await send(key, token, request)

    async def send(key: str, token: UUID, request: ll.SelfRequest) -> bool:
        failures: list[ll.CapacityFailure] = []
        repairs: list[ll.ChapterRepair] = []
        try:
            result = await ll.send_self(
                provider, request, limit_bytes=policy["input_bytes"], record=failures.append, rejected=repairs.append
            )
        except (SelfRefusalError, LLMInvalidResponseError) as exc:
            if repairs:
                await jobs.fail(edition_id, key, token, unknown=False, code=exc.code, repair=repairs[0])
            else:
                await jobs.fail(edition_id, key, token, unknown=False, code=exc.code)
        except ValueError:
            code = failures[0].reason if failures else "invalid_self_result"
            await jobs.fail(edition_id, key, token, unknown=False, code=code)
        except LLMError as exc:
            # Transport loss does not prove that the supplier rejected the request.
            cause = exc.__cause__
            status = cause.response.status_code if isinstance(cause, httpx.HTTPStatusError) else None
            if isinstance(cause, httpx.HTTPStatusError) and status == 429:
                headers = cause.response.headers
                await jobs.fail(
                    edition_id,
                    key,
                    token,
                    unknown=False,
                    code="rate_limited",
                    retry_header=headers.get("retry-after"),
                    limit_scope=headers.get("x-ratelimit-scope"),
                )
                return False
            refused = status in {400, 401, 403, 404, 413, 422}
            code = "provider_auth" if status in {401, 403} else exc.code
            await jobs.fail(edition_id, key, token, unknown=not refused, code=code)
        else:
            return await jobs.finish(edition_id, key, token, result)
        return False

    for stage in ("research", "person"):
        if missing != (stage,):
            continue
        if not await execute(stage):
            return
        refreshed, missing = await jobs.prepare(edition_id)
        if refreshed != policy or not missing or missing == (stage,):
            return
    if "" in missing:
        if not await execute(""):
            return
        refreshed, missing = await jobs.prepare(edition_id)
        if refreshed != policy or "" in missing:
            return

    # Do not consume a lease while waiting for a free provider slot.
    async def consume() -> None:
        for key in pending:
            await execute(key)

    while missing:
        pending = iter(dict.fromkeys(missing))
        sent = False
        async with asyncio.TaskGroup() as group:
            for _ in range(min(policy["parallel"], len(missing))):
                group.create_task(consume())
        # Only a committed intent can earn another round. Contenders, unknown
        # outcomes and exhausted reserves must not poll for capacity.
        if retry_after is not None or not sent:
            break
        refreshed, missing = await jobs.prepare(edition_id)
        if refreshed != policy or "" in missing:
            return
    # Publication locks the mode in its own transaction. Never nest shared
    # mode locks from two connections across a queued exclusive transition.
    if policy.get("editor") == "self_edit_v1":
        from app.modules.astrotype_v2.self_edit_stage import process_edit

        async with admission() as allowed:
            if not allowed:
                return
        # The edit intent rechecks and locks the mode in its own transaction.
        await process_edit(jobs.factory, edition_id, provider)
    await jobs.publish(edition_id)
