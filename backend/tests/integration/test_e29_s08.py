"""E29 admission and outbox, using only private socket-only PostgreSQL."""

import asyncio
from collections.abc import AsyncIterator
from datetime import timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.outline import SELF_V3
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.users.models import User
from tests.integration.test_e29_s04 import command, fresh, migrate, owner, snapshot
from tests.integration.test_e29_s04 import private_pg as private_pg

POLICY: dict[str, Any] = dict(
    seconds=600, calls=20, parallel=3, lease=30, prompt="test", model="mock", input_bytes=5000, attempts=2
)
Sessions = async_sessionmaker[AsyncSession]


@pytest.fixture(scope="module")
def jobs_template(private_pg: dict[str, str]) -> dict[str, str]:
    env = fresh(private_pg, "jobs_template")
    migrate(env, "head")
    return env


@pytest.fixture
async def sessions(jobs_template: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Sessions]:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    name = "jobs_" + uuid4().hex
    command(jobs_template, "createdb", "-T", "jobs_template", name)
    engine = create_async_engine(f"postgresql+asyncpg://e29@/{name}?host={jobs_template['PGHOST']}")
    try:
        async with engine.connect() as conn:
            assert (await conn.execute(text("SELECT current_database(),inet_server_addr()"))).one() == (name, None)
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def seed(sessions: Sessions) -> dict[str, Any]:
    async with sessions.begin() as db:
        uid, pid = await owner(db)
        source = snapshot((uid, pid))
        db.add(source)
        return dict(user_id=uid, profile_id=pid, snapshot_id=source.id, request_id=uuid4(), policy=POLICY, quota=1)


async def admit(sessions: Sessions, args: dict[str, Any]) -> UUID:
    async with sessions.begin() as db:
        return await AstrotypeV2Repository(db).admit_self_job(**args)


async def test_e29_08_01_admission(sessions: Sessions) -> None:
    args = await seed(sessions)
    async with asyncio.timeout(10), asyncio.TaskGroup() as group, sessions.begin() as holder:
        await holder.scalar(select(User.id).where(User.id == args["user_id"]).with_for_update())
        tasks = [group.create_task(admit(sessions, args)) for _ in range(2)]
        waits = text(
            "SELECT count(distinct pid) FROM pg_locks WHERE NOT granted AND locktype IN ('transactionid','tuple')"
        )
        while await holder.scalar(waits) != 2:  # noqa: ASYNC110 - observe actual waiting backends
            await asyncio.sleep(0.01)
    edition_id = tasks[0].result()
    assert tasks[1].result() == edition_id
    async with sessions.begin() as db:
        ed = (await db.scalars(select(m.SelfEditionV3))).one()
        job = (await db.scalars(select(m.SelfJobV3))).one()
        debit = (await db.scalars(select(m.SelfQuotaDebitV3))).one()
        assert ed.id == job.edition_id == debit.edition_id == edition_id
        assert ed.plan_version == "self_v3" and ed.plan == [topic.key for topic in SELF_V3]
        assert job.policy == POLICY and job.stop_reason is None
        assert job.deadline.tzinfo and job.deadline >= job.created_at + timedelta(seconds=600)
        other = snapshot((args["user_id"], args["profile_id"]))
        db.add(other)
    for delta in ({"snapshot_id": other.id}, {"policy": dict(POLICY, model="different")}):
        with pytest.raises(ValueError, match="request_conflict"):
            await admit(sessions, args | delta)
    with pytest.raises(ValueError, match="quota_exhausted"):
        await admit(sessions, args | dict(request_id=uuid4()))
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(m.SelfEditionV3)) == 1


async def test_e29_08_01_roundtrip(private_pg: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    env = fresh(private_pg, "jobs_roundtrip")
    migrate(env, "e29s080001")
    migrate(env, "e29s060001", down=True)
    assert (
        command(env, "psql", "-XAtc", "SELECT to_regclass('self_v3_jobs'),to_regclass('self_v3_quota_debits')").strip()
        == "|"
    )
    migrate(env, "e29s080001")
    assert command(env, "psql", "-XAtc", "SELECT version_num FROM alembic_version").strip() == "e29s080001"

    engine = create_async_engine(env["DATABASE_URL"])
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        args = await seed(factory)
        edition_id = await admit(factory, args)
        assert "self_v3_quota_in_use" in migrate(env, "e29s060001", down=True, fail=True)
        assert await admit(factory, args) == edition_id
    finally:
        await engine.dispose()


async def test_e29_08_01_last_slot(sessions: Sessions) -> None:
    args = await seed(sessions)
    async with sessions() as db:
        await AstrotypeV2Repository(db).admit_self_job(**args)
        await db.rollback()
    results = await asyncio.gather(
        admit(sessions, args), admit(sessions, args | dict(request_id=uuid4())), return_exceptions=True
    )
    assert sum(isinstance(result, UUID) for result in results) == 1
    assert [str(result) for result in results if isinstance(result, ValueError)] == ["quota_exhausted"]
    async with sessions() as db:
        for table in (m.SelfEditionV3, m.SelfJobV3, m.SelfQuotaDebitV3):
            assert await db.scalar(select(func.count()).select_from(table)) == 1


async def test_e29_08_02_dispatch(sessions: Sessions) -> None:
    args = await seed(sessions)
    sent = []

    async def send(key: UUID) -> None:
        sent.append(key)

    async with sessions.begin() as writer, sessions() as reader:
        edition_id = await AstrotypeV2Repository(writer).admit_self_job(**args)
        assert await AstrotypeV2Repository(reader).dispatch_self_job(send) is None
    assert not sent

    async def unavailable(key: UUID) -> None:
        assert key == edition_id
        raise ConnectionError

    async with sessions() as sender:
        with pytest.raises(ConnectionError):
            await AstrotypeV2Repository(sender).dispatch_self_job(unavailable)

    async def blocked(key: UUID) -> None:
        async with sessions() as observer:
            assert await AstrotypeV2Repository(observer).dispatch_self_job(send) is None
            assert await observer.scalar(select(m.SelfJobV3.dispatch_token)) is not None
        await send(key)

    async with sessions() as recovery:
        repo = AstrotypeV2Repository(recovery)
        assert await repo.dispatch_self_job(blocked) == edition_id
        assert await repo.dispatch_self_job(send) is None
    assert sent == [edition_id]
    async with sessions.begin() as worker:
        assert await AstrotypeV2Repository(worker).requeue_self_job(edition_id)
    async with sessions.begin() as crashed:
        claim = await AstrotypeV2Repository(crashed).claim_self_dispatch()
        assert claim and claim[0] == edition_id
    async with sessions.begin() as db:
        await db.execute(update(m.SelfJobV3).values(dispatch_until=func.clock_timestamp() - timedelta(seconds=1)))
    async with sessions() as recovery:
        assert await AstrotypeV2Repository(recovery).dispatch_self_job(send) == edition_id
    async with sessions.begin() as db:
        assert not await AstrotypeV2Repository(db).ack_self_dispatch(*claim)
        assert await db.scalar(select(func.count()).select_from(m.SelfQuotaDebitV3)) == 1
        assert await db.scalar(select(m.SelfJobV3.dispatched_at)) is not None
    assert sent == [edition_id, edition_id]
