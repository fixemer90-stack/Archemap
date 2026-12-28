"""Public Self commands on a socket-only migrated cluster, no broker or external calls."""

import asyncio
from collections.abc import AsyncIterator
from datetime import time
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from sqlalchemy import func, select, text, update

from app.config import settings
from app.core.security import create_access_token
from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2 import self_cutover
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.profiles.models import PersonProfile
from app.modules.users.models import User
from tests.integration.test_e29_s04 import legacy, owner
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import URL, key_of, provider, reply
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_openapi import DETAIL, RETRY, ROOT, check
from tests.integration.test_e29_s09_progress import BASE
from tests.unit.test_astrotype_v2.test_e29_s06 import synthesis
from workers.tasks.self_jobs import run_self_job


@pytest.fixture(autouse=True)
async def mode(monkeypatch: pytest.MonkeyPatch, sessions: Sessions) -> AsyncIterator[None]:
    monkeypatch.setattr(settings, "LLM_MODEL", "mock")
    send = Mock()
    monkeypatch.setattr("workers.tasks.astrotype_v2.generate_natal_report_v2.delay", send)
    yield
    send.assert_not_called()


async def activate(sessions: Sessions) -> None:
    async with sessions.begin() as db:
        await self_cutover.transition(db, expected_epoch=0, target="draining")
        await self_cutover.transition(db, expected_epoch=1, target="v3_only")


async def profile(client: httpx.AsyncClient, sessions: Sessions) -> tuple[UUID, UUID]:
    async with sessions.begin() as db:
        uid, pid = await owner(db)
        await db.execute(update(User).where(User.id == uid).values(is_verified=True, account_tier="free"))
        await db.execute(
            update(PersonProfile)
            .where(PersonProfile.id == pid)
            .values(birth_time=time(10), birth_time_accuracy="exact")
        )
    client.cookies.set("access_token", create_access_token(str(uid))[0])
    return uid, pid


async def test_e29_14_02_create(client: httpx.AsyncClient, sessions: Sessions) -> None:
    uid, pid = await profile(client, sessions)
    await activate(sessions)
    body = dict(profile_id=str(pid), request_id=str(uuid4()))
    responses = await asyncio.gather(*(client.post(BASE, json=body) for _ in range(2)))
    assert [res.status_code for res in responses] == [202, 202]
    result = check(responses[0], ROOT, 202)
    assert result == responses[1].json()
    assert result["narrative_version"] == "self_v3"
    assert (await client.post(BASE, json={"profile_id": str(pid)})).json() == result
    assert (await client.get(BASE + "/generations/" + result["generation_id"])).json()["report_id"] == result[
        "report_id"
    ]
    detail = check(await client.get(BASE + "/" + result["report_id"]), DETAIL, 200)
    assert detail["report"]["deterministic_payload"]["facts"]
    assert detail["report"]["narrative_payload"] is None
    async with sessions() as db:
        for model in (m.SelfJobV3, m.SelfQuotaDebitV3, m.SelfSnapshotV3, m.SelfEditionV3):
            assert await db.scalar(select(func.count()).select_from(model)) == 1
        assert await db.scalar(select(m.NatalReportGeneration.id)) is None
        source = (await db.scalars(select(m.SelfSnapshotV3))).one()
        assert source.chart["context"]["accuracy"] == "exact" and source.chart["proofs"]
        assert source.user_id == uid and source.facts["Sun.sign"] == "Capricorn"


async def test_e29_14_03_edit_and_reentry(client: httpx.AsyncClient, sessions: Sessions) -> None:
    uid, pid = await profile(client, sessions)
    async with sessions.begin() as db:
        old = await legacy(db, (uid, pid), True)
        await db.execute(update(PersonProfile).where(PersonProfile.id == pid).values(birth_time=time(11)))
    await activate(sessions)
    body = {"profile_id": str(pid)}
    assert (await client.post(BASE, json={**body, "force": True})).status_code == 409
    retired = await client.post(BASE, json={**body, "narrative_version": "self_v2"})
    assert retired.status_code == 409 and retired.json()["detail"] == "generation_retired"
    assert (await client.post(BASE, json=body)).json()["report_id"] == str(old)
    async with sessions() as db:
        assert await db.scalar(select(m.SelfSnapshotV3.id)) is None
        assert await db.scalar(select(m.SelfQuotaDebitV3.id)) is None
        assert await db.scalar(select(m.NatalReportGeneration.id)) is None


@pytest.mark.parametrize("outcome", ["success", "timeout", "synthesis", "chapter", "resume"])
async def test_e29_14_04_upgrade_e29_14_07_failure(client: httpx.AsyncClient, sessions: Sessions, outcome: str) -> None:
    uid, pid = await profile(client, sessions)
    async with sessions.begin() as db:
        old = await legacy(db, (uid, pid), True)
    await activate(sessions)
    path = f"{BASE}/{old}"
    previous = check(await client.get(path), DETAIL, 200)["report"]
    ambiguous = await client.post(path + "/regenerate", json={"force": True})
    assert ambiguous.status_code == 409 and ambiguous.json()["detail"] == "new_edition_required"
    create = {"profile_id": str(pid)}
    command = {"upgrade": True, "request_id": str(uuid4())}
    assert (await client.get(path)).json()["can_upgrade"] is True
    async with asyncio.timeout(30), asyncio.TaskGroup() as group, sessions.begin() as holder:
        await holder.scalar(select(User.id).where(User.id == uid).with_for_update())
        targeted = group.create_task(client.post(path + "/regenerate", json=command))
        alternate = group.create_task(client.post(BASE, json={**create, **command, "force": True}))
        waits = text(
            "SELECT count(distinct pid) FROM pg_locks WHERE NOT granted AND locktype IN ('transactionid','tuple')"
        )
        while await holder.scalar(waits) != 2:  # noqa: ASYNC110 - prove both requests contend
            await asyncio.sleep(0.01)
    response = targeted.result()
    assert alternate.result().json() == response.json()
    assert response.status_code == 202
    new = check(response, RETRY, 202)
    eid = UUID(new["report_id"])
    assert eid != old and new["previous_report_id"] == str(old)
    assert (await client.post(BASE, json={**create, **command})).json() == new
    assert (await client.post(BASE, json=create)).json()["report_id"] == str(old)
    assert (
        await client.post(path + "/regenerate", json={"scope": "failed_only", "generation_id": new["generation_id"]})
    ).status_code == 409
    async with sessions() as db:
        source = (await db.scalars(select(m.SelfSnapshotV3))).one()
        packet = self_packet(source.id, source.facts, tuple(source.limitations), proof_snapshot=source.chart)
    accepted = ll.accept_self(packet, synthesis(packet))
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        calls.append(key)
        if outcome == "resume" and key == "potential" and calls.count(key) == 1:
            return httpx.Response(403, json={"error": "test"})
        if outcome == "timeout":
            raise httpx.ReadTimeout("synthetic")
        if outcome == "synthesis":
            return httpx.Response(200, json={"choices": []})
        return reply(request, accepted, key, "" if outcome == "chapter" and key == "desires" else f"Synthetic {key}.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        await run_self_job(eid, Jobs(sessions), provider())
        if outcome == "resume":
            resume = f"{BASE}/{eid}"
            async with sessions.begin() as db:
                await db.execute(
                    update(m.SelfJobV3).where(m.SelfJobV3.stop_reason == "provider_auth").values(stop_reason=None)
                )
                await self_cutover.transition(db, expected_epoch=2, target="paused")
            body = {"scope": "failed_only", "generation_id": new["generation_id"]}
            headers = {"Idempotency-Key": str(uuid4())}
            for url in (resume, resume + "/progress", BASE + "/generations/" + new["generation_id"]):
                state = (await client.get(url)).json()
                assert not state.get("progress", state)["can_retry"]
            assert (await client.post(resume + "/regenerate", json=body, headers=headers)).status_code == 503
            async with sessions.begin() as db:
                await self_cutover.transition(db, expected_epoch=3, target="v3_only")
            assert (await client.get(resume + "/progress")).json()["can_retry"]
            receipt = await client.post(resume + "/regenerate", json=body, headers=headers)
            assert receipt.status_code == 202 and receipt.json()["report_id"] == str(eid)
            sent = len(calls)
            await run_self_job(eid, Jobs(sessions), provider())
            assert calls[sent:] == ["potential"]
            outcome = "success"
    if outcome == "chapter":
        assert calls.count("desires") == 3
    elif outcome != "success":
        assert calls == [""]
    result = (await client.get(f"{BASE}/{eid}")).json()
    expected = {"success": "complete", "chapter": "partial"}.get(outcome, "narrative_failed")
    assert result["progress"]["status"] == expected
    current = str(eid if outcome == "success" else old)
    assert (await client.post(BASE, json=create)).json()["report_id"] == current
    assert (await client.post(path + "/regenerate", json=command)).json() == new
    assert result["previous_report_id"] == str(old)
    if outcome == "success":
        assert (await client.post(BASE, json={**create, **command})).json() == new
        again = {"upgrade": True, "request_id": str(uuid4())}
        requests = [
            client.post(BASE, json={**create, **again}),
            client.post(BASE, json={**create, "upgrade": True, "force": True}),
            client.post(f"{BASE}/{eid}/regenerate", json=again),
            client.post(f"{BASE}/{eid}/regenerate", json={"upgrade": True, "force": False}),
            client.post(path + "/regenerate", json=again),
        ]
        denied = await asyncio.wait_for(asyncio.gather(*requests), timeout=15)
        assert all(res.status_code == 409 for res in denied), [res.status_code for res in denied]
        assert result["can_upgrade"] is False
        async with sessions() as db:
            for model in (m.SelfQuotaDebitV3, m.SelfSnapshotV3, m.SelfEditionV3):
                assert await db.scalar(select(func.count()).select_from(model)) == 1
            assert await db.scalar(select(m.SelfActiveV3.edition_id)) == eid
    old_data = (await client.get(path)).json()
    assert old_data["report"] == previous and old_data["active_report_id"] == current
    assert old_data["can_upgrade"] is False
    if outcome != "success":
        assert old_data["candidate_report_id"] == str(eid)
        assert (await client.post(BASE, json={**create, "upgrade": True})).json() == new
    assert {row["report_id"] for row in result["history"]} == {str(old), current}
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(m.SelfJobV3)) == 1
        assert await db.scalar(select(m.NatalReportGeneration.id)) is None


async def test_e29_14_02_key_binding_and_pause(client: httpx.AsyncClient, sessions: Sessions) -> None:
    uid, pid = await profile(client, sessions)
    await activate(sessions)
    key = str(uuid4())
    body = dict(profile_id=str(pid), request_id=key)
    accepted = await client.post(BASE, json=body)
    assert accepted.status_code == 202
    async with sessions.begin() as db:
        other = PersonProfile(
            user_id=uid,
            name="synthetic",
            birth_time=time(10),
            birth_time_accuracy="exact",
            birth_date=(await db.scalars(select(PersonProfile.birth_date))).one(),
            birth_place="Test",
            latitude=50.0,
            longitude=10.0,
            timezone="UTC",
        )
        db.add(other)
    second = dict(profile_id=str(other.id), request_id=key)
    assert (await client.post(BASE, json=second)).status_code == 409
    async with sessions.begin() as db:
        await self_cutover.transition(db, expected_epoch=2, target="paused")
    assert (await client.post(BASE, json=body)).json() == accepted.json()
    paused = await client.post(BASE, json={"profile_id": str(other.id)})
    assert paused.status_code == 503 and paused.json()["detail"] == "generation_paused"
    async with sessions.begin() as db:
        await self_cutover.transition(db, expected_epoch=3, target="v3_only")
    second["request_id"] = str(uuid4())
    created = await client.post(BASE, json=second)
    assert created.status_code == 202
    assert created.json()["report_id"] != accepted.json()["report_id"]
    assert (await client.post(BASE, json=second)).json() == created.json()
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(m.SelfQuotaDebitV3)) == 2


async def test_e29_14_03_unfinished_archive(client: httpx.AsyncClient, sessions: Sessions) -> None:
    uid, pid = await profile(client, sessions)
    async with sessions.begin() as db:
        old = await legacy(db, (uid, pid), False)
        await db.execute(update(m.NatalReport).where(m.NatalReport.id == old).values(status="narrative_failed"))
    await activate(sessions)
    body = {"profile_id": str(pid)}
    assert (await client.post(BASE, json=body)).json()["report_id"] == str(old)
    async with sessions() as db:
        assert await db.scalar(select(m.SelfQuotaDebitV3.id)) is None
    response = await client.post(f"{BASE}/{old}/regenerate", json={"upgrade": True, "request_id": str(uuid4())})
    assert response.status_code == 202 and response.json()["previous_report_id"] == str(old)
    assert (await client.post(BASE, json=body)).json()["report_id"] == str(old)
    assert (await client.get(f"{BASE}/{old}")).json()["candidate_report_id"] == response.json()["report_id"]


async def test_e29_14_02_unconfirmed_time(client: httpx.AsyncClient, sessions: Sessions) -> None:
    _, pid = await profile(client, sessions)
    async with sessions.begin() as db:
        await db.execute(update(PersonProfile).where(PersonProfile.id == pid).values(birth_time_accuracy="approximate"))
    await activate(sessions)
    denied = await client.post(BASE, json={"profile_id": str(pid)})
    assert denied.status_code == 422 and denied.json()["detail"] == "birth_time_clarification_required"
    async with sessions() as db:
        assert await db.scalar(select(m.SelfQuotaDebitV3.id)) is None
        assert await db.scalar(select(m.SelfSnapshotV3.id)) is None


@pytest.mark.parametrize("force", [False, True])
async def test_retired_before_initial_switch(client: httpx.AsyncClient, sessions: Sessions, force: bool) -> None:
    # Even a new database starts closed, never with an implicit V2 generation.
    _, pid = await profile(client, sessions)
    response = await client.post(BASE, json={"profile_id": str(pid), "force": force})
    assert response.status_code == (409 if force else 503)
    async with sessions() as db:
        assert await db.scalar(select(m.NatalReportGeneration.id)) is None
        assert await db.scalar(select(m.SelfQuotaDebitV3.id)) is None
