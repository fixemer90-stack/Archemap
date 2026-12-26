from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from uuid import UUID

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.outline import SELF_V3
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from tests.integration.test_e29_s04 import edition, fresh, migrate, owner, snapshot
from tests.integration.test_e29_s04 import private_pg as private_pg
from tests.unit.test_astrotype_v2.test_e29_s06 import facts, synthesis

Factory = async_sessionmaker[AsyncSession]


@pytest.fixture(scope="module")
def url(private_pg: dict[str, str]) -> str:
    env = fresh(private_pg, "fencing")
    migrate(env, "head")
    return env["DATABASE_URL"]


@pytest.fixture
async def factory(url: str) -> AsyncIterator[Factory]:
    engine = create_async_engine(url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def seed(factory: Factory) -> UUID:
    async with factory.begin() as db:
        source = snapshot(await owner(db))
        source.facts = facts()
        db.add(source)
        await db.flush()
        ed = edition(source)
        ed.plan = [x.key for x in SELF_V3]
        ed.plan_version = "self_v3"
        db.add(ed)
        return ed.id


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


async def ready(factory: Factory) -> UUID:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await seed(factory)
    jobs = Jobs(factory)
    token = await jobs.claim(eid, "")
    assert token
    req = await jobs.intent(eid, "", token)
    assert req and isinstance(req.source, SelfPacket)
    result = ll.accept_self(req.source, synthesis(req.source))
    assert await jobs.finish(eid, "", token, result)
    return eid


async def test_e29_08_06_late(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid = await ready(factory)
    jobs = Jobs(factory)
    key = "core"
    old = await jobs.claim(eid, key)
    assert old and await jobs.intent(eid, key, old)
    assert await jobs.fail(eid, key, old, unknown=False, code="invalid_json")
    winner = await jobs.claim(eid, key)
    assert winner and await jobs.intent(eid, key, winner)
    body = ll.SelfChapter(version="self_chapter_v3", key=key, body="  Original.\n")
    assert await jobs.finish(eid, key, winner, body)
    assert not await jobs.finish(eid, key, old, body.model_copy(update={"body": "late"}))
    assert not await jobs.finish(eid, key, winner, body)
    async with factory() as db:
        assert await db.scalar(select(m.SelfChapterV3.body).where(m.SelfChapterV3.edition_id == eid)) == body.body
        assert not await db.scalar(select(m.SelfPublicationV3.id).where(m.SelfPublicationV3.edition_id == eid))
