"""Atomic Self publication on a migrated, private PostgreSQL cluster."""

import asyncio
from typing import Any
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from sqlalchemy import event, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.astrotype_v2.self_jobs import Jobs, retry_source_current
from app.modules.astrotype_v2.self_publication import _switch
from app.modules.profiles.models import PersonProfile
from app.modules.users.models import User
from tests.integration.test_e29_s04 import legacy, owner, snapshot
from tests.integration.test_e29_s04 import private_pg as private_pg
from tests.integration.test_e29_s08_worker import POLICY, URL, Factory, key_of, provider, reply
from tests.integration.test_e29_s08_worker import factory as factory
from tests.integration.test_e29_s08_worker import worker_url as worker_url
from tests.unit.test_astrotype_v2.test_e29_s06 import facts, synthesis
from workers.tasks.self_jobs import run_self_job


async def setup(factory: Factory) -> tuple[m.SelfSnapshotV3, UUID, ll.AcceptedSelf]:
    async with factory.begin() as db:
        uid, pid = await owner(db)
        await db.execute(update(User).where(User.id == uid).values(is_verified=True))
        previous = await legacy(db, (uid, pid), True)
        source = snapshot((uid, pid))
        source.facts = facts()
        db.add(source)
        packet = self_packet(source.id, source.facts, tuple(source.limitations))
        return source, previous, ll.accept_self(packet, synthesis(packet))


async def admit(factory: Factory, source: m.SelfSnapshotV3, request: UUID, calls: int = 30) -> UUID:
    async with factory.begin() as db:
        return await AstrotypeV2Repository(db).admit_self_job(
            user_id=source.user_id,
            profile_id=source.profile_id,
            snapshot_id=source.id,
            request_id=request,
            policy={**POLICY, "calls": calls},
            quota=5,
        )


async def generate(
    factory: Factory,
    eid: UUID,
    accepted: ll.AcceptedSelf,
    *,
    duplicate: bool = False,
    jobs: Jobs | None = None,
    label: str = "Synthetic",
) -> None:
    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        return reply(request, accepted, key, "Duplicate" if duplicate else f"{label} {key}.")

    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=respond)
        await run_self_job(eid, jobs or Jobs(factory), provider())
        assert route.call_count == len(accepted.plan.keys) + 1


async def active(factory: Factory, source: m.SelfSnapshotV3) -> UUID | None:
    async with factory() as db:
        return await AstrotypeV2Repository(db).get_self_publication(
            user_id=source.user_id, profile_id=source.profile_id
        )


async def test_e29_09_07_worker_switch(factory: Factory) -> None:
    source, old, accepted = await setup(factory)
    for _ in range(2):
        request = uuid4()
        eid = await admit(factory, source, request)
        assert await active(factory, source) == old
        await generate(factory, eid, accepted)
        assert await active(factory, source) == eid
        assert await admit(factory, source, request) == eid
        old = eid
    async with factory() as db:
        pubs = (await db.scalars(select(m.SelfPublicationV3).filter_by(profile_id=source.profile_id))).all()
        assert len(pubs) == 2
        for pub in pubs:
            assert pub.result == {
                "sections": [
                    dict(key=c.topic.key, title=c.topic.title, body=f"Synthetic {c.topic.key}.")
                    for c in accepted.plan.chapters
                ]
            }


@pytest.mark.parametrize("change", ["revoke", "inactive", "profile", "pre_stale", "source", "invalid", "pointer"])
async def test_e29_09_07_preserves_previous(factory: Factory, change: str) -> None:
    source, old, accepted = await setup(factory)
    if change == "pre_stale":
        async with factory.begin() as db:
            await db.execute(update(PersonProfile).where(PersonProfile.id == source.profile_id).values(latitude=40))
    eid = await admit(factory, source, uuid4())
    with pytest.raises(InterruptedError):
        await generate(factory, eid, accepted, jobs=Interrupted(factory), duplicate=change == "invalid")
    async with factory.begin() as db:
        if change == "revoke":
            await db.execute(update(User).where(User.id == source.user_id).values(is_verified=False))
        elif change == "inactive":
            await db.execute(update(User).where(User.id == source.user_id).values(is_active=False))
        elif change == "profile":
            await db.execute(update(PersonProfile).where(PersonProfile.id == source.profile_id).values(latitude=40))
        elif change == "source":
            db.add(snapshot((source.user_id, source.profile_id)))
        elif change == "pointer":
            old = await legacy(db, (source.user_id, source.profile_id), True)
    with respx.mock(assert_all_mocked=True) as mock:
        await run_self_job(eid, Jobs(factory), provider())
        assert not mock.calls
    assert await active(factory, source) == old
    async with factory() as db:
        assert not await db.scalar(select(m.SelfPublicationV3.id).filter_by(edition_id=eid))
        assert await db.scalar(select(m.SelfJobV3.stop_reason).filter_by(edition_id=eid)) == "publication_rejected"
        assert await db.scalar(select(m.NatalReport.narrative_payload).filter_by(id=old)) == {
            "sections": [{"body": "original"}]
        }


class Interrupted(Jobs):
    async def publish(self, eid: UUID) -> None:
        raise InterruptedError


async def test_e29_09_07_race_on_restart(factory: Factory) -> None:
    source, old, accepted = await setup(factory)
    candidates = {}
    for label in ("First", "Second"):
        eid = await admit(factory, source, uuid4(), calls=11)
        candidates[eid] = label
        with pytest.raises(InterruptedError):
            await generate(factory, eid, accepted, jobs=Interrupted(factory), label=label)
    assert await active(factory, source) == old
    messages: list[UUID] = []

    async def send(key: UUID) -> None:
        messages.append(key)

    for _ in candidates:
        async with factory() as db:
            await AstrotypeV2Repository(db).dispatch_self_job(send)
    assert set(messages) == set(candidates)
    with respx.mock(assert_all_mocked=True) as mock:
        async with asyncio.timeout(10), asyncio.TaskGroup() as group, factory.begin() as holder:
            await holder.scalar(select(User.id).where(User.id == source.user_id).with_for_update())
            for key in messages:
                group.create_task(run_self_job(key, Jobs(factory), provider()))
            waits = text(
                "SELECT count(distinct pid) FROM pg_locks WHERE NOT granted AND locktype IN ('transactionid','tuple')"
            )
            while await holder.scalar(waits) != 2:  # noqa: ASYNC110 - prove both transactions are waiting
                await asyncio.sleep(0.01)
        winner = await active(factory, source)
        assert winner in candidates
        for key in messages:
            await run_self_job(key, Jobs(factory), provider())
        assert not mock.calls
    async with factory() as db:
        pub = (await db.scalars(select(m.SelfPublicationV3).filter_by(profile_id=source.profile_id))).one()
        assert pub.edition_id == winner
        assert [s["body"] for s in pub.result["sections"]] == [f"{candidates[winner]} {k}." for k in accepted.plan.keys]
        assert await AstrotypeV2Repository(db).claim_self_dispatch() is None


async def test_e29_09_07_rollback_and_redelivery(factory: Factory) -> None:
    source, old, accepted = await setup(factory)
    eid = await admit(factory, source, uuid4())

    def interrupt(*args: Any) -> None:
        raise InterruptedError

    # Fail after the publication INSERT, before the pointer INSERT can commit.
    event.listen(m.SelfActiveV3, "before_insert", interrupt)
    try:
        with pytest.raises(InterruptedError):
            await generate(factory, eid, accepted)
    finally:
        event.remove(m.SelfActiveV3, "before_insert", interrupt)
    assert await active(factory, source) == old
    async with factory() as db:
        assert not await db.scalar(select(m.SelfPublicationV3.id).filter_by(edition_id=eid))
        assert await db.scalar(select(m.SelfJobV3.stop_reason).filter_by(edition_id=eid)) == "publication_pending"
    with respx.mock(assert_all_mocked=True) as mock:
        await run_self_job(eid, Jobs(factory), provider())
        assert not mock.calls
    assert await active(factory, source) == eid


@pytest.mark.parametrize("retry", [False, True])
@pytest.mark.parametrize("writer_first", [False, True])
async def test_snapshot_fence(factory: Factory, retry: bool, writer_first: bool) -> None:
    source, old, accepted = await setup(factory)
    eid = await admit(factory, source, uuid4())
    with pytest.raises(InterruptedError):
        await generate(factory, eid, accepted, jobs=Interrupted(factory))

    async def check() -> bool:
        if not retry:
            await Jobs(factory).publish(eid)
            return await active(factory, source) == eid
        async with factory.begin() as db:
            ed = (await db.scalars(select(m.SelfEditionV3).filter_by(id=eid))).one()
            job = (await db.scalars(select(m.SelfJobV3).filter_by(edition_id=eid))).one()
            return await retry_source_current(db, ed, job)

    async def insert(db: AsyncSession) -> None:
        db.add(snapshot((source.user_id, source.profile_id)))
        await db.flush()

    async with asyncio.timeout(10), asyncio.TaskGroup() as group, factory.begin() as holder:
        if writer_first:
            await insert(holder)
            waiter = group.create_task(check())
        else:
            ed = (await holder.scalars(select(m.SelfEditionV3).filter_by(id=eid))).one()
            job = (await holder.scalars(select(m.SelfJobV3).filter_by(edition_id=eid))).one()
            if retry:
                assert await retry_source_current(holder, ed, job)
            else:
                assert await _switch(holder, ed, job)

            async def write() -> bool:
                async with factory.begin() as db:
                    await insert(db)
                return True

            waiter = group.create_task(write())
        blocked = text(
            "SELECT EXISTS (SELECT FROM pg_locks WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))"
        )
        while not await holder.scalar(blocked):
            assert not waiter.done(), "operation bypassed snapshot fence"
            await asyncio.sleep(0.01)
    assert waiter.result() is not writer_first
    assert await active(factory, source) == (old if retry or writer_first else eid)


async def test_profile_update_inverted_start(factory: Factory) -> None:
    async with factory.begin() as writer:
        started = await writer.scalar(text("SELECT now()"))
        source, old, accepted = await setup(factory)
        assert started is not None and started < source.created_at
        await writer.execute(update(PersonProfile).where(PersonProfile.id == source.profile_id).values(latitude=40))
    # Admission sees the edited profile, so its fingerprint alone cannot detect the stale snapshot.
    eid = await admit(factory, source, uuid4())
    async with factory.begin() as db:
        ed = (await db.scalars(select(m.SelfEditionV3).filter_by(id=eid))).one()
        job = (await db.scalars(select(m.SelfJobV3).filter_by(edition_id=eid))).one()
        assert not await retry_source_current(db, ed, job)
    await generate(factory, eid, accepted)
    assert await active(factory, source) == old


async def test_snapshot_inverted_start(factory: Factory) -> None:
    async with factory.begin() as writer:
        await writer.execute(text("SELECT now()"))
        source, old, accepted = await setup(factory)
        eid = await admit(factory, source, uuid4())
        replacement = snapshot((source.user_id, source.profile_id))
        replacement.facts = facts()
        writer.add(replacement)
    async with factory.begin() as db:
        ed = (await db.scalars(select(m.SelfEditionV3).filter_by(id=eid))).one()
        job = (await db.scalars(select(m.SelfJobV3).filter_by(edition_id=eid))).one()
        assert not await retry_source_current(db, ed, job)
    await generate(factory, eid, accepted)
    assert await active(factory, source) == old
    # The late insert is usable even though its transaction predates the profile.
    packet = self_packet(replacement.id, replacement.facts, tuple(replacement.limitations))
    current = await admit(factory, replacement, uuid4())
    await generate(factory, current, ll.accept_self(packet, synthesis(packet)))
    assert await active(factory, source) == current
