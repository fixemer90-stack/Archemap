"""Self V3 rollout: real API, private socket-only PostgreSQL and intercepted sends."""

from uuid import UUID, uuid4

import httpx
import pytest
import respx
from sqlalchemy import func, select, update

from app.config import settings
from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from app.modules.astrotype_v2.self_jobs import Jobs
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import POLICY, URL, key_of, provider, reply
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_progress import BASE, login
from tests.integration.test_e29_s09_switch import Interrupted, active, admit, generate, setup
from tests.unit.test_astrotype_v2.test_e29_s06 import synthesis
from workers.tasks.self_jobs import run_self_job


async def test_e29_13_02_new_order_off_preserves_history(
    client: httpx.AsyncClient, sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    source, old, accepted = await setup(sessions)
    request = uuid4()
    eid = await admit(sessions, source, request)
    await generate(sessions, eid, accepted)
    await login(client, sessions, eid)
    monkeypatch.setattr(settings, "self_v3_write_enabled", False)
    assert await admit(sessions, source, request) == eid
    async with sessions.begin() as db:
        repo = AstrotypeV2Repository(db)
        with pytest.raises(ValueError, match="self_v3_write_disabled"):
            await repo.admit_self_job(
                user_id=source.user_id,
                profile_id=source.profile_id,
                snapshot_id=source.id,
                request_id=uuid4(),
                policy=POLICY,
                quota=5,
            )
        with pytest.raises(ValueError, match="self_v3_write_disabled"):
            await repo.create_self_candidate(
                user_id=source.user_id,
                profile_id=source.profile_id,
                snapshot_id=source.id,
                request_id=uuid4(),
                plan_version="self_v3",
                plan=list(accepted.plan.keys),
            )
    async with sessions() as db:
        for model in (m.SelfEditionV3, m.SelfJobV3, m.SelfQuotaDebitV3):
            assert await db.scalar(select(func.count()).select_from(model)) == 1
    assert await active(sessions, source) == eid
    for rid in (old, eid):
        assert (await client.get(f"{BASE}/{rid}")).status_code == 200


async def test_e29_13_02_retry_disabled(
    client: httpx.AsyncClient, sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    source, _, accepted = await setup(sessions)
    eid = await admit(sessions, source, uuid4())
    job = await login(client, sessions, eid)
    path = f"{BASE}/{eid}"

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        if key == "desires":
            return httpx.Response(403, json={"error": "denied"})
        return reply(request, accepted, key, f"Synthetic {key}.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        await run_self_job(eid, Jobs(sessions), provider(), retry_after={})
    async with sessions.begin() as db:
        await db.execute(update(m.SelfJobV3).where(m.SelfJobV3.stop_reason == "provider_auth").values(stop_reason=None))
    assert (await client.get(path + "/progress")).json()["can_retry"] is True
    monkeypatch.setattr(settings, "self_v3_write_enabled", False)
    response = await client.post(
        path + "/regenerate",
        json={"scope": "failed_only", "generation_id": str(job.id)},
        headers={"Idempotency-Key": str(uuid4())},
    )
    assert response.status_code == 409
    assert (await client.get(path + "/progress")).json()["can_retry"] is False


async def test_e29_13_03_disable_before_intent(sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    source, old, accepted = await setup(sessions)
    eid = await admit(sessions, source, uuid4())
    jobs = Jobs(sessions)
    token = await jobs.claim(eid, "")
    assert token
    request = await jobs.intent(eid, "", token)
    assert request and isinstance(request.source, SelfPacket)
    result = ll.accept_self(request.source, synthesis(request.source))
    assert await jobs.finish(eid, "", token, result)

    class StopBeforeSend(Jobs):
        async def intent(self, eid: UUID, key: str, token: UUID) -> ll.SelfRequest | None:
            monkeypatch.setattr(settings, "self_v3_write_enabled", False)
            return await super().intent(eid, key, token)

    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        route = mock.post(URL).respond(403, json={"error": "denied"})
        await run_self_job(eid, StopBeforeSend(sessions), provider())
        assert not settings.self_v3_write_enabled
        assert route.call_count == 0
    assert await active(sessions, source) == old
    async with sessions() as db:
        rows = (await db.scalars(select(m.SelfAttemptV3).where(m.SelfAttemptV3.chapter_key != ""))).all()
        assert rows and all(row.status == "cancelled" and row.intent_at is None for row in rows)
        assert await db.scalar(select(m.SelfSynthesisV3.edition_id)) == eid
    assert await jobs.claim(eid, accepted.plan.keys[-1]) is None


async def test_e29_13_03_disabled_dispatch(sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    source, _, _ = await setup(sessions)
    eid = await admit(sessions, source, uuid4())
    monkeypatch.setattr(settings, "self_v3_write_enabled", False)
    async with sessions.begin() as db:
        assert await AstrotypeV2Repository(db).claim_self_dispatch() is None
    assert await Jobs(sessions).claim(eid, "") is None


@pytest.mark.parametrize("stop_at", ["pending", "last_result"])
async def test_e29_13_04_shutoff_fences_publication(
    sessions: Sessions, monkeypatch: pytest.MonkeyPatch, stop_at: str
) -> None:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    source, old, accepted = await setup(sessions)
    eid = await admit(sessions, source, uuid4())

    class Delayed(Interrupted):
        completed = 0

        async def finish(self, eid: UUID, key: str, token: UUID, result: ll.SelfChapter | ll.AcceptedSelf) -> bool:
            if key:
                self.completed += 1
            if self.completed == len(accepted.plan.keys) and stop_at == "last_result":
                monkeypatch.setattr(settings, "self_v3_write_enabled", False)
            return await super().finish(eid, key, token, result)

    with pytest.raises(InterruptedError):
        await generate(sessions, eid, accepted, jobs=Delayed(sessions))
    if stop_at == "pending":
        monkeypatch.setattr(settings, "self_v3_write_enabled", False)
        await Jobs(sessions).publish(eid)
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    await Jobs(sessions).publish(eid)
    assert await active(sessions, source) == old
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(m.SelfChapterV3)) == len(accepted.plan.keys)
        assert await db.scalar(select(m.SelfJobV3.stop_reason)) == "publication_rejected"
