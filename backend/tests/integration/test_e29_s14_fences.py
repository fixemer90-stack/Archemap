"""Self cutover against migrated disposable PostgreSQL only."""

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from app.config import settings
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions


async def test_e29_14_01_irreversible(sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.astrotype_v2.self_cutover import self_mode, transition

    async with sessions.begin() as db:
        assert await self_mode(db) == "legacy"
        with pytest.raises(ValueError):
            await transition(db, expected_epoch=0, target="v3_only")
    for epoch, target in enumerate(("draining", "v3_only", "paused", "v3_only")):
        async with sessions.begin() as db:
            await transition(db, expected_epoch=epoch, target=target)
        monkeypatch.setattr(settings, "self_v3_write_enabled", False)
        async with sessions.begin() as db:
            assert await self_mode(db) == target
            with pytest.raises(ValueError):
                await transition(db, expected_epoch=epoch, target="paused")
            with pytest.raises(DBAPIError, match="invalid_self_transition"):
                async with db.begin_nested():
                    await db.execute(text("UPDATE self_generation_control SET mode='legacy', epoch=epoch+1"))


def test_e29_14_01_cli_and_downgrade(private_pg: dict[str, str]) -> None:
    import sys

    from tests.integration.test_e29_s04 import command, fresh, migrate

    env = fresh(private_pg, "mode_control")
    migrate(env, "head")
    migrate(env, "e29s090001", down=True)
    migrate(env, "head")
    cli = (sys.executable, "-m", "scripts.self_cutover")
    assert "legacy 0" in command(env, *cli)
    command(env, *cli, "--to", "draining", "--expected-epoch", "0", fail=True)
    command(env, *cli, "--to", "draining", "--expected-epoch", "0", "--confirm-database", "mode_control")
    assert "draining 1" in command(env, *cli)
    assert "self_cutover_irreversible" in migrate(env, "e29s090001", down=True, fail=True)
    assert "draining 1" in command(env, *cli)


async def test_e29_14_05_duplicate_and_unversioned(sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import AsyncMock, Mock
    from uuid import uuid4

    from httpx import AsyncClient
    from sqlalchemy import func, select

    from app.modules.astrotype_v2 import models as m
    from app.modules.astrotype_v2.self_cutover import transition
    from tests.integration.test_e29_s09_access import legacy
    from workers.tasks import astrotype_v2 as worker

    uid, pid, _, previous = await legacy(sessions)
    gid = uuid4()
    async with sessions.begin() as db:
        db.add(m.NatalReportGeneration(user_id=uid, profile_id=pid, generation_id=gid))
    monkeypatch.setattr(worker, "async_session_factory", sessions)
    send, enqueue = AsyncMock(side_effect=AssertionError), Mock(side_effect=AssertionError)
    monkeypatch.setattr(AsyncClient, "send", send)
    monkeypatch.setattr(worker.generate_natal_report_v2, "apply_async", enqueue)
    for epoch, target in enumerate(("draining", "v3_only", "paused")):
        async with sessions.begin() as db:
            await transition(db, expected_epoch=epoch, target=target)
        for job in (gid, gid, previous):
            result = await worker._generate_natal_report_v2_async(
                user_id=str(uid), profile_id=str(pid), generation_id=str(job), force=True
            )
            assert result["status"] == "retired"
    async with sessions() as db:
        for model in (m.SelfJobV3, m.SelfQuotaDebitV3, m.SelfEditionV3):
            assert await db.scalar(select(func.count()).select_from(model)) == 0
        assert await db.scalar(select(func.count()).select_from(m.NatalReport)) == 1
    send.assert_not_called()
    enqueue.assert_not_called()


async def test_e29_14_06_late_result(sessions: Sessions) -> None:
    from sqlalchemy import update

    from app.modules.astrotype_v2.models import NatalReport
    from app.modules.astrotype_v2.self_cutover import transition
    from tests.integration.test_e29_s09_access import legacy

    _, _, rid, _ = await legacy(sessions)
    async with sessions.begin() as late:
        report = await late.get(NatalReport, rid)
        assert report is not None
        for epoch, target in enumerate(("draining", "v3_only")):
            async with sessions.begin() as db:
                await transition(db, expected_epoch=epoch, target=target)
        with pytest.raises(DBAPIError, match="self_v2_retired"):
            async with late.begin_nested():
                await late.execute(
                    update(NatalReport).where(NatalReport.id == rid).values(narrative_payload={"late": True})
                )
    async with sessions() as db:
        stored = await db.get(NatalReport, rid)
        assert stored is not None and stored.narrative_payload == {"private": "secret"}


async def test_e29_14_05_refinement_queue(sessions: Sessions) -> None:
    from unittest.mock import Mock
    from uuid import uuid4

    from app.core.exceptions import ConflictError
    from app.modules.astrotype_v2.self_cutover import transition
    from app.modules.profiles.dispatch import dispatch_pending_birth_data_revisions
    from app.modules.profiles.refinement import BirthDataRevisionRepository, BirthDataSnapshot
    from tests.integration.test_e29_s04 import owner

    async with sessions.begin() as db:
        uid, pid = await owner(db)
        other, second = await owner(db)
        snapshot = BirthDataSnapshot(None, "unknown", "Synthetic", 50, 10, "UTC")
        await BirthDataRevisionRepository(db).create_revision(
            user_id=uid,
            profile_id=pid,
            new_snapshot=snapshot,
            idempotency_key="one",
            request_hash="a" * 64,
            generation_id=uuid4(),
        )
    async with sessions.begin() as db:
        await transition(db, expected_epoch=0, target="draining")
    sender = Mock()
    async with sessions() as db:
        assert await dispatch_pending_birth_data_revisions(db, sender=sender) == (0, 0)
        sender.assert_not_called()
        with pytest.raises(ConflictError):
            await BirthDataRevisionRepository(db).create_revision(
                user_id=other,
                profile_id=second,
                new_snapshot=snapshot,
                idempotency_key="two",
                request_hash="b" * 64,
                generation_id=uuid4(),
            )


async def test_e29_14_01_drain_serializes_admitted_work(sessions: Sessions) -> None:
    import asyncio

    from app.modules.astrotype_v2.self_cutover import self_mode, transition

    async with (
        asyncio.timeout(10),
        sessions.begin() as writer,
        asyncio.TaskGroup() as group,
        sessions.begin() as admitted,
    ):
        assert await self_mode(admitted) == "legacy"
        pid = await writer.scalar(text("SELECT pg_backend_pid()"))
        group.create_task(transition(writer, expected_epoch=0, target="draining"))
        while not await admitted.scalar(text("SELECT pg_backend_pid()=ANY(pg_blocking_pids(:pid))"), {"pid": pid}):  # noqa: ASYNC110
            await asyncio.sleep(0.01)
    async with sessions() as db:
        assert await self_mode(db) == "draining"


@pytest.mark.parametrize("drain_after", ["running", "provider"])
async def test_e29_14_06_provider_boundary(
    sessions: Sessions, monkeypatch: pytest.MonkeyPatch, drain_after: str
) -> None:
    from unittest.mock import AsyncMock

    from sqlalchemy import select

    from app.modules.astrotype_v2 import models as m
    from app.modules.astrotype_v2.repository import AstrotypeV2Repository
    from app.modules.astrotype_v2.self_cutover import transition
    from tests.integration.test_e29_s09_access import legacy
    from tests.unit.test_astrotype_v2.test_worker_runtime import _outline, _ready_segment, _synthesis
    from workers.tasks import astrotype_v2 as worker

    await legacy(sessions)
    async with sessions.begin() as db:
        chart = (await db.scalars(select(m.NatalChart))).one()
        outline = _outline(chart.id)
        db.add(outline)

    probe = AsyncMock(
        side_effect=[_ready_segment(key, chart_id=chart.id, outline_id=outline.id) for key in outline.section_keys]
    )
    monkeypatch.setattr(worker, "run_segment_generation_v2", probe)
    monkeypatch.setattr(worker, "get_llm_provider", object)
    async with sessions() as db:
        commit = db.commit

        async def checkpoint() -> None:
            await commit()
            if drain_after == "running" or probe.await_count:
                for epoch, target in enumerate(("draining", "v3_only")):
                    async with sessions.begin() as writer:
                        await transition(writer, expected_epoch=epoch, target=target)

        monkeypatch.setattr(db, "commit", checkpoint)
        with pytest.raises(RuntimeError, match="self_v2_retired"):
            await worker._ensure_llm_segments(
                repository=AstrotypeV2Repository(db),
                outline=outline,
                synthesis=_synthesis(chart.id),
                existing_segments=[],
            )
    assert probe.await_count == (0 if drain_after == "running" else len(outline.section_keys))
    async with sessions() as db:
        rows = (await db.scalars(select(m.ReportSegmentGeneration))).all()
        assert len(rows) == len(outline.section_keys) and all(row.status == "running" for row in rows)
