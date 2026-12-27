from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.outline import SELF_V3
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from tests.integration.test_e29_s04 import fresh, migrate, owner, snapshot
from tests.integration.test_e29_s04 import private_pg as private_pg
from tests.unit.test_astrotype_v2.test_e29_s06 import facts, synthesis

Factory = async_sessionmaker[AsyncSession]


@pytest.fixture(scope="module")
def url(private_pg: dict[str, str]) -> str:
    env = fresh(private_pg, "fencing")
    migrate(env, "head")
    return env["DATABASE_URL"]


@pytest.fixture
async def factory(url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Factory]:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    monkeypatch.setenv("SELF_V3_WRITE_ENABLED", "true")
    engine = create_async_engine(url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def seed(factory: Factory, *, calls: int = 25, prompt: str = "self_chapter_v3_free") -> UUID:
    async with factory.begin() as db:
        source = snapshot(await owner(db))
        source.facts = facts()
        db.add(source)
        await db.flush()
        return await AstrotypeV2Repository(db).admit_self_job(
            user_id=source.user_id,
            profile_id=source.profile_id,
            snapshot_id=source.id,
            request_id=uuid4(),
            quota=2,
            policy=dict(
                seconds=180,
                calls=calls,
                parallel=2,
                lease=30,
                prompt=prompt,
                model="mock",
                input_bytes=100000,
                attempts=3,
            ),
        )


async def test_e29_08_03_claim(factory: Factory) -> None:
    eid = await seed(factory)
    from app.modules.astrotype_v2.self_jobs import Jobs

    async with factory.begin() as db:
        await db.scalar(select(m.SelfEditionV3.id).where(m.SelfEditionV3.id == eid).with_for_update())
        tasks = [asyncio.create_task(Jobs(factory).claim(eid, "")) for _ in range(2)]
        async with asyncio.timeout(5):
            while (  # noqa: ASYNC110 - observe actual waiting backends
                await db.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")) != 2
            ):
                await asyncio.sleep(0.02)
    winners = await asyncio.gather(*tasks)
    assert winners.count(None) == 1
    async with factory() as db:
        row = (await db.scalars(select(m.SelfAttemptV3).where(m.SelfAttemptV3.edition_id == eid))).one()
        assert row.lease_token and row.lease_token in winners and not row.intent_at


async def test_e29_08_04_intent(factory: Factory) -> None:
    from sqlalchemy import event

    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await seed(factory)
    jobs = Jobs(factory)
    token = await jobs.claim(eid, "")
    assert token
    sent = []

    async def transport() -> None:
        if await jobs.intent(eid, "", token):
            async with factory() as db:
                assert await db.scalar(select(m.SelfAttemptV3.intent_at).where(m.SelfAttemptV3.edition_id == eid))
                sent.append(token)

    def reject(*args: object) -> None:
        raise RuntimeError("commit lost")

    async with factory() as session:
        engine = session.get_bind()
    event.listen(engine, "commit", reject)
    try:
        with pytest.raises(RuntimeError, match="commit lost"):
            await transport()
    finally:
        event.remove(engine, "commit", reject)
    assert not sent
    await transport()
    await transport()
    assert sent == [token]


async def expire(factory: Factory, token: UUID) -> None:
    async with factory.begin() as db:
        await db.execute(
            update(m.SelfAttemptV3)
            .where(m.SelfAttemptV3.lease_token == token)
            .values(lease_until=func.clock_timestamp())
        )


async def test_e29_08_05_crash(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await seed(factory)
    jobs = Jobs(factory)
    first = await jobs.claim(eid, "")
    assert first
    await expire(factory, first)
    second = await Jobs(factory).claim(eid, "")
    assert second and second != first
    assert await jobs.intent(eid, "", second)
    await expire(factory, second)
    assert await Jobs(factory).claim(eid, "") is None
    async with factory() as db:
        assert list(
            await db.scalars(
                select(m.SelfAttemptV3.status).where(m.SelfAttemptV3.edition_id == eid).order_by(m.SelfAttemptV3.number)
            )
        ) == ["cancelled", "unknown"]


async def ready(factory: Factory, *, prompt: str = "self_chapter_v3_free") -> UUID:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await seed(factory, prompt=prompt)
    jobs = Jobs(factory)
    token = await jobs.claim(eid, "")
    assert token
    req = await jobs.intent(eid, "", token)
    assert req and isinstance(req.source, SelfPacket)
    result = ll.accept_self(req.source, synthesis(req.source))
    assert await jobs.finish(eid, "", token, result)
    return eid


@pytest.mark.parametrize("revision", ["self_chapter_v3_free", "self_chapter_v3_explicit"])
async def test_e29_12_08_pinned(factory: Factory, revision: str) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await ready(factory, prompt=revision)
    jobs = Jobs(factory)
    token = await jobs.claim(eid, "core")
    assert token
    request = await jobs.intent(eid, "core", token)
    assert request and request.chapter_prompt == revision
    assert ('"version": "self_chapter_v3"' in request.messages()[0]["content"]) == (
        revision == "self_chapter_v3_explicit"
    )


@pytest.mark.parametrize(
    "revision", ["self_chapter_v3_free", "self_chapter_v3_explicit", "self_chapter_v3_depth", "self_chapter_v3_wording"]
)
async def test_e29_12_14_pin(factory: Factory, revision: str) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await ready(factory, prompt=revision)
    token = await Jobs(factory).claim(eid, "action")
    assert token
    request = await Jobs(factory).intent(eid, "action", token)
    assert request and request.chapter_prompt == revision
    assert ("цель остаётся прежней" in request.messages()[0]["content"]) == (
        revision in ("self_chapter_v3_depth", "self_chapter_v3_wording")
    )
    assert ("в Овне" in request.messages()[0]["content"]) == (revision == "self_chapter_v3_wording")


async def test_e29_08_06_late(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await ready(factory)
    jobs = Jobs(factory)
    key = "core"
    old = await jobs.claim(eid, key)
    assert old and await jobs.intent(eid, key, old)
    assert await jobs.fail(eid, key, old, unknown=False, code="invalid_json")
    assert not await jobs.claim(eid, key)
    winner = await jobs.claim(eid, key, retry_after=old)
    assert winner and await jobs.intent(eid, key, winner)
    body = ll.SelfChapter(version="self_chapter_v3", key=key, body="  Original.\n")
    assert await jobs.finish(eid, key, winner, body)
    assert not await jobs.finish(eid, key, old, body.model_copy(update={"body": "late"}))
    assert not await jobs.finish(eid, key, winner, body)
    async with factory() as db:
        assert await db.scalar(select(m.SelfChapterV3.body).where(m.SelfChapterV3.edition_id == eid)) == body.body
        assert not await db.scalar(select(m.SelfPublicationV3.id).where(m.SelfPublicationV3.edition_id == eid))


async def test_e29_08_07_budget(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await seed(factory, calls=1)
    jobs = Jobs(factory)
    token = await jobs.claim(eid, "")
    assert token and await jobs.intent(eid, "", token)
    assert await jobs.fail(eid, "", token, unknown=False, code="invalid_json")
    async with factory() as db:
        assert (
            await db.scalar(select(m.SelfJobV3.stop_reason).where(m.SelfJobV3.edition_id == eid)) == "calls_exhausted"
        )
    assert await Jobs(factory).claim(eid, "", retry_after=token) is None


async def test_e29_08_10_unknown_slot(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await ready(factory)
    jobs = Jobs(factory)
    first = await jobs.claim(eid, "core")
    assert first and await jobs.intent(eid, "core", first)
    second = await jobs.claim(eid, "action")
    assert second and await jobs.intent(eid, "action", second)
    await expire(factory, first)
    assert not await Jobs(factory).claim(eid, "desires")


async def test_e29_08_11_lost_last_call(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await seed(factory, calls=1)
    token = await Jobs(factory).claim(eid, "")
    assert token and await Jobs(factory).intent(eid, "", token)
    await expire(factory, token)
    assert not (await Jobs(factory).prepare(eid))[1]
    async with factory() as db:
        assert (
            await db.scalar(select(m.SelfJobV3.stop_reason).where(m.SelfJobV3.edition_id == eid)) == "calls_exhausted"
        )


async def test_e29_08_07_intent_count(factory: Factory) -> None:
    from app.modules.astrotype_v2 import self_jobs as jobs

    eid = await seed(factory)
    worker = jobs.Jobs(factory)
    token = await worker.claim(eid, "")
    assert token
    async with factory() as db:
        history = await jobs._history(db, eid)
        assert jobs.exhaustion(history, "", calls=1, attempts=1) is None
    assert await worker.intent(eid, "", token)
    async with factory() as db:
        history = await jobs._history(db, eid)
        assert jobs.exhaustion(history, "", calls=1, attempts=2) == "calls_exhausted"
        assert jobs.exhaustion(history, "", calls=2, attempts=1) == "attempts_exhausted"


async def test_e29_08_08_reuse(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await ready(factory)
    jobs = Jobs(factory)
    policy, keys = await jobs.prepare(eid)
    assert keys == tuple(x.key for x in SELF_V3)
    async with factory() as db:
        sid = await db.scalar(select(m.SelfEditionV3.snapshot_id).where(m.SelfEditionV3.id == eid))
        assert sid
    with pytest.raises(ValueError, match="incompatible"):
        await jobs.prepare(eid, prompt="self_chapter_v3_initial")
    with pytest.raises(ValueError, match="incompatible"):
        await jobs.prepare(eid, snapshot_id=uuid4())
    assert await jobs.prepare(eid, snapshot_id=sid, prompt=policy["prompt"]) == (policy, keys)
    assert not await jobs.claim(eid, "")


async def test_e29_08_03_processes(factory: Factory, url: str) -> None:
    import sys

    eid = await seed(factory)
    code = """
import asyncio,sys
from uuid import UUID
from sqlalchemy.ext.asyncio import async_sessionmaker,create_async_engine
from app.modules.astrotype_v2.self_jobs import Jobs
async def claim():
    url,eid=sys.stdin.readline().split()
    engine=create_async_engine(url)
    try:
        print(bool(await Jobs(async_sessionmaker(engine)).claim(UUID(eid),'')))
    finally:await engine.dispose()
asyncio.run(claim())
"""

    async def launch() -> bytes:
        p = await asyncio.create_subprocess_exec(
            sys.executable, "-c", code, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
        )
        out, _ = await p.communicate(f"{url} {eid}\n".encode())
        assert p.returncode == 0
        return out.strip().splitlines()[-1]

    async with factory.begin() as db:
        await db.scalar(select(m.SelfEditionV3.id).where(m.SelfEditionV3.id == eid).with_for_update())
        tasks = [asyncio.create_task(launch()) for _ in range(2)]
        async with asyncio.timeout(30):
            while await db.scalar(text("SELECT count(*) FROM pg_locks WHERE NOT granted")) != 2:  # noqa: ASYNC110
                await asyncio.sleep(0.02)
    assert sorted(await asyncio.gather(*tasks)) == [b"False", b"True"]


@pytest.mark.parametrize("revision", ["self_chapter_v3_wording", "self_chapter_v3_output"])
async def test_e29_12_20_restart(factory: Factory, revision: str) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await ready(factory, prompt=revision)
    jobs = Jobs(factory)
    token = await jobs.claim(eid, "potential")
    assert token
    first = await jobs.intent(eid, "potential", token)
    assert first and first.chapter_prompt == revision
    assert await jobs.fail(eid, "potential", token, unknown=False, code="wrong_version")
    resumed = Jobs(factory)
    assert not await resumed.claim(eid, "potential")
    retry = await resumed.claim(eid, "potential", automatic=True)
    assert retry and retry != token
    second = await resumed.intent(eid, "potential", retry)
    assert second and second.chapter_prompt == revision and second.messages() == first.messages()
    assert ("self_author_input_v3" in str(second.messages())) == (revision == "self_chapter_v3_wording")
    chapter = ll.SelfChapter(version="self_chapter_v3", key="potential", body="Можно попробовать иначе.")
    assert await resumed.finish(eid, "potential", retry, chapter)
    assert not await Jobs(factory).claim(eid, "potential")
