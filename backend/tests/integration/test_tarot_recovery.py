"""Recovery regressions on the migrated, socket-only E27 test database."""

import asyncio
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.modules.tarot import repository, service, worker
from app.modules.tarot.models import TarotAttempt, TarotReading
from app.modules.tarot.recovery import collect_due
from app.modules.users.models import User
from tests.integration.test_tarot_storage import TS, _attempt, _owner, _reading

pytest_plugins = ("tests.integration.test_tarot_storage",)


@dataclass
class RecoveryDB:
    sessions: async_sessionmaker[AsyncSession]
    now: datetime = TS
    owners: set[UUID] = field(default_factory=set)
    enabled: bool = True

    async def seed(
        self,
        *,
        owner: UUID | None = None,
        state: Literal["queued", "running", "ready"] = "queued",
        age: int = 0,
        due_in: int = 0,
        lease_in: int | None = None,
        dispatched: bool = False,
        offset: int = 0,
        verified: bool = True,
    ) -> tuple[TarotReading, TarotAttempt]:
        async with self.sessions.begin() as s:
            if owner is None:
                owner = await _owner(s)
                self.owners.add(owner)
                account = await s.get(User, owner)
                assert account is not None
                account.is_verified = verified
            row = _reading(owner, state=state, offset=offset)
            s.add(row)
            await s.flush()
            attempt = _attempt(row)
            attempt.created_at = self.now - timedelta(seconds=age)
            attempt.next_enqueue_at = self.now + timedelta(seconds=due_in)
            if lease_in is not None:
                attempt.lease_token = uuid4()
                attempt.lease_until = self.now + timedelta(seconds=lease_in)
            if dispatched:
                attempt.dispatch_at = self.now - timedelta(seconds=2)
            s.add(attempt)
        return row, attempt

    async def read(self, attempt: TarotAttempt) -> tuple[TarotReading, TarotAttempt]:
        async with self.sessions() as s:
            reading = await s.get(TarotReading, attempt.reading_id)
            saved = await s.get(TarotAttempt, attempt.id)
            assert reading is not None and saved is not None
            return reading, saved


@pytest.fixture
async def recovery_db(tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[RecoveryDB]:
    assert isinstance(tarot_session.bind, AsyncEngine)
    db = RecoveryDB(async_sessionmaker(tarot_session.bind, expire_on_commit=False))

    async def clock(_: AsyncSession) -> datetime:
        return db.now

    monkeypatch.setattr(repository, "clock", clock)
    monkeypatch.setattr(service, "generation_enabled", lambda: db.enabled)
    try:
        yield db
    finally:
        if db.owners:
            async with db.sessions.begin() as s:
                await s.execute(delete(User).where(User.id.in_(db.owners)))


async def test_due_ids_are_committed_and_throttled_across_concurrent_sweeps(recovery_db: RecoveryDB) -> None:
    db = recovery_db
    original, due = await db.seed(age=10)
    _, future = await db.seed(due_in=120)
    _, unverified = await db.seed(verified=False)
    batches = await asyncio.wait_for(asyncio.gather(collect_due(db.sessions), collect_due(db.sessions)), timeout=5)
    assert sorted(batches, key=len) == [[], [due.id]]
    row, saved = await db.read(due)
    assert row.state == saved.state == "queued"
    assert (row.active_no, row.cards, row.natal, row.input_digest) == (
        original.active_no,
        original.cards,
        original.natal,
        original.input_digest,
    )
    assert saved.next_enqueue_at == TS + timedelta(seconds=60)
    assert (await db.read(future))[1].next_enqueue_at == future.next_enqueue_at
    assert (await db.read(unverified))[1].next_enqueue_at == unverified.next_enqueue_at
    db.now = TS + timedelta(seconds=59)
    assert await collect_due(db.sessions) == []
    db.now = TS + timedelta(seconds=60)
    assert await collect_due(db.sessions) == [due.id]
    assert (await db.read(due))[1].next_enqueue_at == TS + timedelta(seconds=120)


@pytest.mark.parametrize("enabled", [True, False])
async def test_expired_leases_use_the_durable_dispatch_marker(recovery_db: RecoveryDB, enabled: bool) -> None:
    db = recovery_db
    db.enabled = enabled
    original, pre = await db.seed(state="running", age=250, lease_in=0)
    _, post = await db.seed(state="running", age=310, lease_in=-1, dispatched=True)
    _, live = await db.seed(state="running", age=305, lease_in=1, dispatched=True)
    _, old_pre = await db.seed(state="running", age=300, lease_in=-1)

    assert await collect_due(db.sessions) == ([pre.id] if enabled else [])
    row, saved = await db.read(pre)
    assert row.state == saved.state == "queued"
    assert (row.active_no, row.cards, row.natal) == (original.active_no, original.cards, original.natal)
    assert (saved.lease_token, saved.lease_until, saved.dispatch_at, saved.finished_at, saved.error_code) == (None,) * 5
    assert saved.next_enqueue_at == TS + timedelta(seconds=60 if enabled else 0)
    row, saved = await db.read(post)
    assert row.state == saved.state == "failed"
    assert (row.updated_at, saved.finished_at, saved.error_code) == (TS, TS, "outcome_unknown")
    assert (saved.dispatch_at, saved.lease_token, saved.lease_until) == (
        post.dispatch_at,
        post.lease_token,
        post.lease_until,
    )
    assert (await db.read(live))[1].state == "running"
    assert (await db.read(old_pre))[1].error_code == "queue_timeout"
    assert post.lease_token is not None
    assert not await worker.settle(db.sessions, worker.Lease(post.id, post.lease_token), body="late result")
    if enabled:
        assert pre.lease_token is not None
        replacement = await worker.claim(db.sessions, pre.id)
        assert replacement is not None and replacement.token != pre.lease_token
        assert not await worker.mark_dispatch(db.sessions, worker.Lease(pre.id, pre.lease_token))


async def test_pause_defers_dispatch_but_not_queue_timeout(recovery_db: RecoveryDB) -> None:
    db = recovery_db
    db.enabled = False
    _, young = await db.seed(age=298)
    _, expired = await db.seed(age=300, due_in=30)
    _, ready = await db.seed(state="ready", age=900, dispatched=True)
    assert await collect_due(db.sessions) == []
    assert (await db.read(young))[1].next_enqueue_at == TS
    row, saved = await db.read(expired)
    assert row.state == saved.state == "failed"
    assert (saved.error_code, saved.finished_at, saved.dispatch_at) == ("queue_timeout", TS, None)
    assert (await db.read(ready))[0].body == "Ready body"
    db.now = TS + timedelta(seconds=1)
    db.enabled = True
    assert await collect_due(db.sessions) == [young.id]
    db.now = TS + timedelta(seconds=2)
    assert await collect_due(db.sessions) == []
    assert (await db.read(young))[1].error_code == "queue_timeout"


@pytest.mark.parametrize("deleting", [True, False])
async def test_sweep_skips_locked_owner_without_blocking_others(recovery_db: RecoveryDB, deleting: bool) -> None:
    db = recovery_db
    held, due = await db.seed(age=30)
    _, free = await db.seed(age=29)
    async with db.sessions.begin() as locker:
        if deleting:
            await locker.execute(delete(User).where(User.id == held.user_id))
        else:
            await locker.execute(select(User.id).where(User.id == held.user_id).with_for_update())
        assert await asyncio.wait_for(collect_due(db.sessions), timeout=5) == [free.id]
    assert await collect_due(db.sessions) == ([] if deleting else [due.id])
    if deleting:
        async with db.sessions() as observer:
            assert await observer.get(TarotAttempt, due.id) is None
            assert await observer.get(TarotReading, held.id) is None


async def test_sweep_caps_batch_at_one_hundred(recovery_db: RecoveryDB) -> None:
    db = recovery_db
    first, earliest = await db.seed(age=200)
    expected = [earliest.id]
    for offset in range(1, 101):
        _, later = await db.seed(owner=first.user_id, offset=offset, age=200 - offset)
        expected.append(later.id)
    assert await collect_due(db.sessions) == expected[:100]
    assert await collect_due(db.sessions) == expected[100:]
