import asyncio
from datetime import time
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from sqlalchemy import delete, func, select, update
from sqlalchemy.exc import DBAPIError, IntegrityError

from app.config import settings
from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2 import self_cutover
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.profiles.dispatch import dispatch_pending_birth_data_revisions
from app.modules.profiles.models import PersonProfile, ProfileBirthDataRevision
from app.modules.profiles.refinement import BirthDataProfileDeletionConflictError
from app.modules.profiles.service import ProfileService
from tests.integration.test_e29_s04 import command, legacy, migrate
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import URL, key_of, provider, reply
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_progress import BASE
from tests.integration.test_e29_s14 import activate, profile
from tests.integration.test_e29_s14 import mode as mode
from tests.unit.test_astrotype_v2.test_e29_s06 import synthesis
from workers.tasks.self_jobs import run_self_job

BODY = dict(
    birth_time="11:45", birth_time_accuracy="exact", birth_place="Test", latitude=50, longitude=10, timezone="UTC"
)


@pytest.fixture(autouse=True)
def enable(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "BIRTH_DATA_REFINEMENT_ENABLED", True)
    monkeypatch.setattr("celery.app.task.Task.apply_async", Mock(side_effect=AssertionError))


@pytest.mark.parametrize("outcome", ["success", "timeout", "stale", "expired_publication", "partial"])
async def test_refine_v3(client: httpx.AsyncClient, sessions: Sessions, outcome: str) -> None:
    uid, pid = await profile(client, sessions)
    async with sessions.begin() as db:
        old = await legacy(db, (uid, pid), True)
    await activate(sessions)
    path = f"/api/v1/profiles/{pid}/birth-data-refinements"
    headers = {"Idempotency-Key": str(uuid4())}
    first, second = await asyncio.gather(*(client.post(path, json=BODY, headers=headers) for _ in range(2)))
    assert first.status_code == second.status_code == 202
    assert first.json() == second.json()
    result = first.json()
    assert (await client.post(path, json={**BODY, "birth_time": "09:00"}, headers=headers)).status_code == 409
    assert (
        await client.post(path, json={**BODY, "birth_time": "09:00"}, headers={"Idempotency-Key": str(uuid4())})
    ).status_code == 429
    async with sessions() as db:
        assert await db.scalar(select(m.NatalReportGeneration.id)) is None
        revision = (await db.scalars(select(ProfileBirthDataRevision))).one()
        job = (await db.scalars(select(m.SelfJobV3))).one()
        assert revision.generation_id is None and revision.self_job_id == job.id == UUID(result["generation_id"])
        assert job.policy["publication"]["previous"] == str(old)
        assert job.policy["publication"]["revision"]
        assert await db.scalar(select(PersonProfile.birth_time)) == time(11, 45)
        assert revision.new_snapshot["birth_time"] == "11:45:00"
        source = (await db.scalars(select(m.SelfSnapshotV3))).one()
        assert "11:45" in str(source.chart["context"])
        eid = job.edition_id
        packet = self_packet(source.id, source.facts, tuple(source.limitations), proof_snapshot=source.chart)
    progress = path + "/" + result["revision_id"]
    pending = (await client.get(progress)).json()
    assert pending["report_id"] is None and pending["status"] in {"queued", "processing"}
    accepted = ll.accept_self(packet, synthesis(packet))

    def respond(request: httpx.Request) -> httpx.Response:
        if outcome == "timeout":
            raise httpx.ReadTimeout("synthetic")
        key = key_of(request)
        if outcome == "partial" and key == "desires":
            return reply(request, accepted, key, "")
        return reply(request, accepted, key, f"Synthetic {key}.")

    if outcome == "stale":
        async with sessions.begin() as db:
            await db.execute(update(PersonProfile).where(PersonProfile.id == pid).values(birth_time=time(13)))

    class Interrupted(Jobs):
        async def publish(self, eid: UUID) -> None:
            return

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        jobs = Interrupted(sessions) if outcome == "expired_publication" else Jobs(sessions)
        await run_self_job(eid, jobs, provider())
    if outcome == "expired_publication":
        assert (await client.get(progress)).json()["status"] == "processing"
        async with sessions.begin() as db:
            await db.execute(update(m.SelfJobV3).values(deadline=func.clock_timestamp()))
        assert (await client.get(progress)).json()["status"] == "failed"
        await Jobs(sessions).publish(eid)
    final = (await client.get(progress)).json()
    success = outcome == "success"
    assert final["status"] == ("ready" if success else "failed"), final
    assert final["report_id"] == (str(eid) if success else None)
    assert final["chart_id"] is None
    assert final["generation_id"] == result["generation_id"]
    assert (await client.post(BASE, json={"profile_id": str(pid)})).json()["report_id"] == str(eid if success else old)
    assert (await client.get(f"{BASE}/{old}")).status_code == 200
    assert (await client.post(path, json=BODY, headers=headers)).json() == result
    async with sessions() as db:
        if outcome not in {"timeout", "partial"}:
            assert await db.scalar(select(ProfileBirthDataRevision.status)) == final["status"]
        assert await dispatch_pending_birth_data_revisions(db, sender=Mock(side_effect=AssertionError)) == (0, 0)
    async with sessions() as db:
        assert await db.scalar(select(m.NatalReportGeneration.id)) is None
        assert await db.scalar(select(ProfileBirthDataRevision.status)) == final["status"]


async def test_refine_after_v3_order(
    client: httpx.AsyncClient, sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.profiles.refinement import create_geocode_selection_token
    from tests.integration.test_e29_s09_switch import generate

    _, pid = await profile(client, sessions)
    await activate(sessions)
    order = await client.post(BASE, json={"profile_id": str(pid)})
    old = UUID(order.json()["report_id"])
    async with sessions() as db:
        source = (await db.scalars(select(m.SelfSnapshotV3))).one()
        packet = self_packet(source.id, source.facts, tuple(source.limitations), proof_snapshot=source.chart)
    await generate(sessions, old, ll.accept_self(packet, synthesis(packet)))
    previous = (await client.get(f"{BASE}/{old}")).json()["report"]
    assert previous["status"] == "complete"
    path = f"/api/v1/profiles/{pid}/birth-data-refinements"
    for clock in ("10:00", "10:00:00.123"):
        unchanged = await client.post(
            path, json={**BODY, "birth_time": clock}, headers={"Idempotency-Key": str(uuid4())}
        )
        assert unchanged.status_code == 400 and unchanged.json()["code"] == "birth_data_unchanged"
    # Even a valid place token cannot turn a label or sub-precision jitter into new inputs.
    monkeypatch.setattr("app.modules.profiles.router.get_redis_client", Mock())
    monkeypatch.setattr("app.modules.profiles.router.TimezoneResolver.resolve", AsyncMock(return_value="UTC"))
    token = create_geocode_selection_token(
        secret=settings.SECRET_KEY, place="Alias", latitude=50, longitude=10, timezone="UTC"
    )
    alias = {
        **BODY,
        "birth_time": "10:00",
        "birth_place": "Alias",
        "latitude": 50.0000001,
        "geocode_selection_token": token,
    }
    unchanged = await client.post(path, json=alias, headers={"Idempotency-Key": str(uuid4())})
    assert unchanged.status_code == 400 and unchanged.json()["code"] == "birth_data_unchanged"
    # A previous failed correction may have moved the profile away from the active snapshot.
    async with sessions.begin() as db:
        await db.execute(update(PersonProfile).where(PersonProfile.id == pid).values(birth_time=time(12)))
    back = await client.post(path, json={**BODY, "birth_time": "10:00"}, headers={"Idempotency-Key": str(uuid4())})
    assert back.status_code == 400 and back.json()["code"] == "birth_data_unchanged"
    async with sessions() as db:
        assert await db.scalar(select(PersonProfile.birth_time)) == time(12)
        assert await db.scalar(select(ProfileBirthDataRevision.id)) is None
    response = await client.post(path, json=BODY, headers={"Idempotency-Key": str(uuid4())})
    assert response.status_code == 202
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(m.SelfQuotaDebitV3)) == 2
        job = (await db.scalars(select(m.SelfJobV3).filter_by(id=UUID(response.json()["generation_id"])))).one()
        assert job.policy["publication"]["previous"] == str(old)
        assert await db.scalar(select(m.SelfActiveV3.edition_id)) == old
        assert await db.scalar(select(m.NatalReportGeneration.id)) is None
    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(return_value=httpx.Response(403, json={"error": "test"}))
        await run_self_job(job.edition_id, Jobs(sessions), provider())
    assert (await client.get(path + "/" + response.json()["revision_id"])).json()["status"] == "failed"
    reader = (await client.get(f"{BASE}/{old}")).json()
    assert reader["active_report_id"] == str(old) and reader["report"] == previous
    assert reader["can_upgrade"] is False and reader["candidate_report_id"] == str(job.edition_id)
    assert (await client.post(BASE, json={"profile_id": str(pid), "upgrade": True})).status_code == 409


async def test_stalled_refinement(client: httpx.AsyncClient, sessions: Sessions) -> None:
    _, pid = await profile(client, sessions)
    await activate(sessions)
    path = f"/api/v1/profiles/{pid}/birth-data-refinements"
    response = await client.post(path, json=BODY, headers={"Idempotency-Key": str(uuid4())})
    progress = path + "/" + response.json()["revision_id"]
    async with sessions.begin() as db:
        await db.execute(update(m.SelfJobV3).values(deadline=func.clock_timestamp()))
    assert (await client.get(progress)).json()["status"] == "failed"
    async with sessions() as db:
        assert await dispatch_pending_birth_data_revisions(db, sender=Mock(side_effect=AssertionError)) == (0, 0)
    async with sessions() as db:
        assert await db.scalar(select(ProfileBirthDataRevision.status)) == "failed"


@pytest.mark.parametrize(
    "case", ["legacy", "draining", "paused", "disabled", "approximate", "offset", "invalid_policy"]
)
async def test_rejected_refinement(
    client: httpx.AsyncClient, sessions: Sessions, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    _, pid = await profile(client, sessions)
    if case == "draining":
        async with sessions.begin() as db:
            await self_cutover.transition(db, expected_epoch=0, target="draining")
    elif case != "legacy":
        await activate(sessions)
    path = f"/api/v1/profiles/{pid}/birth-data-refinements"
    payload = BODY.copy()
    if case == "paused":
        async with sessions.begin() as db:
            await self_cutover.transition(db, expected_epoch=2, target="paused")
    elif case == "disabled":
        monkeypatch.setattr(settings, "self_v3_write_enabled", False)
    elif case == "invalid_policy":
        monkeypatch.setattr(settings, "LLM_MODEL", "")
    elif case == "approximate":
        payload["birth_time_accuracy"] = "approximate"
    elif case == "offset":
        payload["birth_time"] = "11:45:00+02:00"
    resp = await client.post(path, json=payload, headers={"Idempotency-Key": str(uuid4())})
    if case in {"approximate", "offset"}:
        assert resp.status_code == 422 and resp.json()["code"] == "birth_time_clarification_required"
    else:
        assert resp.status_code == 503 and resp.json()["code"] == "birth_data_refinement_disabled"
    async with sessions() as db:
        assert await db.scalar(select(PersonProfile.birth_time)) == time(10)
        for model in (
            m.SelfJobV3,
            m.SelfQuotaDebitV3,
            m.SelfSnapshotV3,
            ProfileBirthDataRevision,
            m.NatalReportGeneration,
        ):
            assert await db.scalar(select(model.id)) is None


@pytest.mark.parametrize("status", ["queued", "ready"])
async def test_legacy_receipt_never_relays(client: httpx.AsyncClient, sessions: Sessions, status: str) -> None:
    from app.modules.profiles.refinement import canonical_request_hash
    from app.modules.profiles.schemas import BirthDataRefinementRequest

    uid, pid = await profile(client, sessions)
    path = f"/api/v1/profiles/{pid}/birth-data-refinements"
    key, gid, rid = str(uuid4()), uuid4(), uuid4()
    headers = {"Idempotency-Key": key}
    async with sessions.begin() as db:
        db.add(m.NatalReportGeneration(user_id=uid, profile_id=pid, generation_id=gid, status=status))
        await db.flush()
        db.add(
            ProfileBirthDataRevision(
                id=rid,
                user_id=uid,
                profile_id=pid,
                generation_id=gid,
                status=status,
                previous_snapshot={"birth_time": "10:00:00"},
                new_snapshot=BODY,
                changed_fields=["birth_time"],
                idempotency_key=key,
                request_hash=canonical_request_hash(pid, BirthDataRefinementRequest.model_validate(BODY)),
            )
        )
    send = Mock(side_effect=AssertionError)
    for cutover in (False, True):
        if cutover:
            await activate(sessions)
        resp = await client.post(path, json=BODY, headers=headers)
        assert resp.status_code == 202
        assert resp.json()["revision_id"] == str(rid) and resp.json()["generation_id"] == str(gid)
        progress = await client.get(f"{path}/{rid}")
        assert progress.json()["status"] == ("failed" if status == "queued" else "ready")
        async with sessions() as db:
            revision = (await db.scalars(select(ProfileBirthDataRevision))).one()
            assert revision.status == status and revision.dispatch_attempts == 0
            assert await dispatch_pending_birth_data_revisions(db, sender=send) == (0, 0)
        send.assert_not_called()
    async with sessions() as db:
        assert (await db.scalars(select(m.NatalReportGeneration.status))).one() == status
        assert await db.scalar(select(m.SelfJobV3.id)) is None
        assert await db.scalar(select(PersonProfile.birth_time)) == time(10)
        assert await db.scalar(select(ProfileBirthDataRevision.dispatch_status)) == "pending"


async def test_revision_integrity(client: httpx.AsyncClient, sessions: Sessions, jobs_template: dict[str, str]) -> None:
    uid, pid = await profile(client, sessions)
    await activate(sessions)
    path = f"/api/v1/profiles/{pid}/birth-data-refinements"
    headers = {"Idempotency-Key": str(uuid4())}
    receipt = await client.post(path, json=BODY, headers=headers)
    assert receipt.status_code == 202
    async with sessions.begin() as db:
        with pytest.raises(BirthDataProfileDeletionConflictError):
            await ProfileService(db).delete(pid, uid)
        for statement in (delete(PersonProfile).where(PersonProfile.id == pid), delete(m.SelfJobV3)):
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    await db.execute(statement)
        with pytest.raises(DBAPIError, match="immutable_birth_job"):
            async with db.begin_nested():
                await db.execute(update(ProfileBirthDataRevision).values(self_job_id=uuid4()))
        await self_cutover.transition(db, expected_epoch=2, target="paused")
    assert (await client.post(path, json=BODY, headers=headers)).json() == receipt.json()
    # Refuse a downgrade that would orphan an accepted correction, with no partial DDL.
    url = sessions.kw["bind"].url
    assert url.database.startswith("jobs_") and url.query["host"] == jobs_template["PGHOST"]
    env = {**jobs_template, "DATABASE_URL": str(url), "PGDATABASE": url.database}
    assert "generation_id" in migrate(env, "e29s140001", down=True, fail=True)
    assert command(env, "psql", "-XAtc", "SELECT version_num FROM alembic_version").strip() == "e30s010001"
    assert (await client.get(path + "/" + receipt.json()["revision_id"])).json()["generation_id"] == receipt.json()[
        "generation_id"
    ]
    await profile(client, sessions)
    assert (await client.get(path + "/" + receipt.json()["revision_id"])).status_code == 403


async def test_place_change_is_pinned_and_replayable(
    client: httpx.AsyncClient, sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.modules.profiles.refinement import create_geocode_selection_token

    _, pid = await profile(client, sessions)
    await activate(sessions)
    path = f"/api/v1/profiles/{pid}/birth-data-refinements"
    headers = {"Idempotency-Key": str(uuid4())}
    payload = {**BODY, "birth_place": "Moscow", "latitude": 55.75, "longitude": 37.62, "timezone": "Europe/Moscow"}
    token = create_geocode_selection_token(
        secret=settings.SECRET_KEY, place="Moscow", latitude=55.75, longitude=37.62, timezone="Europe/Moscow"
    )
    cache = AsyncMock()
    cache.get.return_value = None
    monkeypatch.setattr("app.modules.profiles.router.get_redis_client", lambda: cache)
    assert (await client.post(path, json=payload, headers=headers)).status_code == 422
    resp = await client.post(path, json={**payload, "geocode_selection_token": token}, headers=headers)
    assert resp.status_code == 202
    async with sessions.begin() as db:
        job = (await db.scalars(select(m.SelfJobV3))).one()
        source = (await db.scalars(select(m.SelfSnapshotV3))).one()
        assert "08:45" in str(source.chart["context"])
        assert await db.scalar(select(PersonProfile.timezone)) == "Europe/Moscow"
        await db.execute(update(PersonProfile).where(PersonProfile.id == pid).values(birth_place="Later"))
    assert await Jobs(sessions).claim(job.edition_id, "")
    progress = (await client.get(path + "/" + resp.json()["revision_id"])).json()
    assert progress["status"] == "processing" and progress["report_id"] is None
    assert (await client.post(path, json=payload, headers=headers)).json() == resp.json()
    async with sessions() as db:
        assert await db.scalar(select(PersonProfile.birth_place)) == "Later"
