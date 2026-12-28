"""T14 before/after removal: real routes, disposable PG, registered tasks and intercepted wire."""

import asyncio
import json
from collections import Counter
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from unittest.mock import Mock, patch
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from sqlalchemy import select, update
from sqlalchemy.exc import DBAPIError

from app.config import settings
from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.astrotype_v2.self_cutover import transition
from app.modules.profiles.dispatch import dispatch_pending_birth_data_revisions
from app.modules.profiles.models import PersonProfile
from tests.integration.test_e29_refinement import BODY
from tests.integration.test_e29_s04 import legacy
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import URL, key_of, provider, reply
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_progress import BASE
from tests.integration.test_e29_s11 import pages
from tests.integration.test_e29_s14 import activate, profile
from tests.unit.test_astrotype_v2.test_e29_s06 import synthesis
from workers.celery_app import app
from workers.tasks import astrotype_v2 as worker
from workers.tasks import self_dispatch


@pytest.fixture
async def wire(monkeypatch: pytest.MonkeyPatch, sessions: Sessions) -> AsyncIterator[respx.MockRouter]:
    monkeypatch.setattr(settings, "LLM_MODEL", "mock")
    monkeypatch.setattr(settings, "BIRTH_DATA_REFINEMENT_ENABLED", True)
    # The compatibility handlers can become sync no-ops; never require private async helpers.
    monkeypatch.setattr(self_dispatch, "async_session_factory", sessions)
    monkeypatch.setattr(self_dispatch, "_provider", provider)
    loop = asyncio.get_running_loop()
    monkeypatch.setattr(worker, "async_session_factory", sessions, raising=False)
    monkeypatch.setattr(
        worker, "run_async_in_worker", lambda c: asyncio.run_coroutine_threadsafe(c, loop).result(10), raising=False
    )
    enqueue = Mock(side_effect=AssertionError("unexpected broker publication"))
    monkeypatch.setattr(app, "send_task", enqueue)
    for name in ("generate_natal_report", "reconcile_interrupted_narratives"):
        monkeypatch.setattr(app.tasks[f"astrotype_v2.{name}"], "apply_async", enqueue)
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        mock.route(name="outbound").respond(500)
        yield mock
        enqueue.assert_not_called()
        for call in mock.calls:
            request = call.request
            assert request.method == "POST" and str(request.url) == URL
            messages = json.loads(request.content)["messages"]
            payload = json.loads(messages[1]["content"])
            if key_of(request):
                # Output-only prompts omit the input version by design.
                assert "self_chapter_v3" in messages[0]["content"]
                assert {"key", "facts", "materials", "limits"} <= payload.keys()
            else:
                assert payload["version"] == "self_input_v3"


async def archive(sessions: Sessions) -> list[list[object]]:
    # Compare every column, including IDs, timestamps and the delayed queue receipt.
    async with sessions() as db:
        return [
            list((await db.execute(select(model.__table__).order_by(model.id))).all())
            for model in (m.NatalReport, m.NatalReportGeneration, m.ReportSegmentGeneration)
        ]


async def historical(client: httpx.AsyncClient, rid: UUID) -> tuple[object, list[str]]:
    path = f"{BASE}/{rid}"
    detail = await client.get(path)
    pdf = await client.get(path + "/pdf", headers={"Cache-Control": "no-cache"})
    assert detail.status_code == pdf.status_code == 200
    assert "no-store" in pdf.headers["cache-control"]
    report = detail.json()["report"]
    body = report["narrative_payload"]["sections"][0]["body"]
    text = pages(pdf.content)
    assert body == "original" and body in " ".join(text)
    return report, text


async def deliver(uid: UUID, pid: UUID, gid: UUID) -> None:
    generate = app.tasks["astrotype_v2.generate_natal_report"]
    reconcile = app.tasks["astrotype_v2.reconcile_interrupted_narratives"]
    for _ in range(2):
        result = await asyncio.to_thread(
            generate.run, user_id=str(uid), profile_id=str(pid), generation_id=str(gid), force=True
        )
        assert result["status"] == "retired"
        assert await asyncio.to_thread(reconcile.run) == 0


async def dispatch(eid: UUID) -> None:
    with patch.object(self_dispatch.generate, "apply_async") as queue:
        await self_dispatch.relay()
        queue.assert_called_once()
        report_id, token = queue.call_args.kwargs["args"]
        assert report_id == str(eid)
    await self_dispatch.consume(eid, UUID(token))


async def author(sessions: Sessions, wire: respx.MockRouter, *, fail_once: bool = False) -> UUID:
    async with sessions() as db:
        source = (await db.scalars(select(m.SelfSnapshotV3))).one()
        job = (await db.scalars(select(m.SelfJobV3))).one()
        assert (await db.scalars(select(m.SelfQuotaDebitV3.edition_id))).one() == job.edition_id
        assert (await db.scalars(select(m.SelfEditionV3.id))).one() == job.edition_id
    packet = self_packet(source.id, source.facts, tuple(source.limitations), proof_snapshot=source.chart)
    accepted = ll.accept_self(packet, synthesis(packet))
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        calls.append(key)
        if fail_once and key == "potential" and calls.count(key) == 1:
            return httpx.Response(403, json={"error": "synthetic"})
        return reply(request, accepted, key, f"Synthetic {key}.")

    assert not wire.calls
    wire["outbound"].mock(side_effect=respond)
    await dispatch(job.edition_id)
    assert calls[0] == "" and Counter(calls[1:]) == Counter(accepted.plan.keys)
    assert len(wire.calls) == len(calls)
    return job.edition_id


async def test_e29_14_15_upgrade_history_and_redelivery(
    client: httpx.AsyncClient, sessions: Sessions, wire: respx.MockRouter
) -> None:
    uid, pid = await profile(client, sessions)
    gid = uuid4()
    async with sessions.begin() as db:
        old = await legacy(db, (uid, pid), True)
        other = PersonProfile(
            id=uuid4(),
            user_id=uid,
            name="Second",
            birth_date=date(2001, 1, 1),
            birth_place="Test",
            latitude=50,
            longitude=10,
            timezone="UTC",
        )
        db.add(other)
        await db.flush()
        second = await legacy(db, (uid, other.id), True)
        await db.execute(
            update(m.NatalReport).filter_by(id=second).values(status="narrative_failed", narrative_payload=None)
        )
        db.add(
            m.NatalReportGeneration(
                user_id=uid,
                profile_id=pid,
                generation_id=gid,
                status="running",
                updated_at=datetime.now(UTC) - timedelta(days=2),
            )
        )
    before = await archive(sessions)
    original = await historical(client, old)
    await activate(sessions)
    assert await historical(client, old) == original
    second_path = f"{BASE}/{second}"
    other_before = (await client.get(second_path)).json()
    assert other_before["report"]["id"] == str(second) and other_before["report"]["status"] == "narrative_failed"
    path = f"{BASE}/{old}/regenerate"
    create = {"profile_id": str(pid)}
    assert (await client.post(BASE, json=create)).json()["report_id"] == str(old)
    for url, body in ((BASE, create), (path, {})):
        assert (await client.post(url, json={**body, "narrative_version": "self_v2"})).status_code == 409
        assert (await client.post(url, json={**body, "force": True})).status_code == 409
    async with sessions() as db:
        assert await db.scalar(select(m.SelfJobV3.id)) is None
        assert await db.scalar(select(m.SelfQuotaDebitV3.id)) is None
    command = {"upgrade": True, "request_id": str(uuid4())}
    one, two = await asyncio.gather(client.post(path, json=command), client.post(BASE, json={**create, **command}))
    assert one.status_code == two.status_code == 202 and one.json() == two.json()
    receipt = one.json()
    assert receipt["previous_report_id"] == str(old) and receipt["narrative_version"] == "self_v3"
    eid = await author(sessions, wire, fail_once=True)
    assert str(eid) == receipt["report_id"] and eid != old
    sent = len(wire.calls)
    assert await historical(client, old) == original
    await deliver(uid, pid, gid)
    async with sessions.begin() as db:
        job = (await db.scalars(select(m.SelfJobV3))).one()
        assert job.stop_reason == "provider_auth"
        job.stop_reason = None  # synthetic operator clearance, not an automatic retry
        await transition(db, expected_epoch=2, target="paused")
    await deliver(uid, pid, gid)
    async with sessions.begin() as db:
        with pytest.raises(DBAPIError, match="self_v2_retired"):
            async with db.begin_nested():
                await db.execute(update(m.NatalReport).filter_by(id=old).values(narrative_payload={"late": True}))
    retry = f"{BASE}/{eid}/regenerate"
    body_retry = {"scope": "failed_only", "generation_id": receipt["generation_id"]}
    headers = {"Idempotency-Key": str(uuid4())}
    assert (await client.post(retry, json=body_retry, headers=headers)).status_code == 503
    await self_dispatch.relay()
    await self_dispatch.consume(eid, uuid4())
    assert len(wire.calls) == sent and await archive(sessions) == before
    async with sessions.begin() as db:
        await transition(db, expected_epoch=3, target="v3_only")
    resumed = await client.post(retry, json=body_retry, headers=headers)
    assert resumed.status_code == 202 and resumed.json()["report_id"] == str(eid)
    await dispatch(eid)
    assert (await client.post(path, json=command)).json() == receipt
    detail = (await client.get(f"{BASE}/{eid}")).json()
    assert detail["active_report_id"] == str(eid) and detail["progress"]["status"] == "complete"
    assert {row["report_id"] for row in detail["history"]} == {str(old), str(eid)}
    assert await historical(client, old) == original
    assert (await client.get(second_path)).json() == other_before
    assert (await client.post(BASE, json={"profile_id": str(other.id)})).json()["report_id"] == str(second)
    assert await archive(sessions) == before
    async with sessions() as db:
        for model in (m.SelfJobV3, m.SelfQuotaDebitV3, m.SelfPublicationV3, m.SelfActiveV3):
            assert (await db.scalars(select(model.edition_id))).one() == eid
    assert [key_of(call.request) for call in wire.calls[sent:]] == ["potential"]


@pytest.mark.parametrize("refine", [False, True])
async def test_e29_14_15_new_or_refined(
    client: httpx.AsyncClient, sessions: Sessions, wire: respx.MockRouter, refine: bool
) -> None:
    uid, pid = await profile(client, sessions)
    if refine:
        async with sessions.begin() as db:
            await legacy(db, (uid, pid), True)
    before = await archive(sessions)
    await activate(sessions)
    if refine:
        path = f"/api/v1/profiles/{pid}/birth-data-refinements"
        result = await client.post(path, json=BODY, headers={"Idempotency-Key": str(uuid4())})
    else:
        result = await client.post(BASE, json={"profile_id": str(pid), "request_id": str(uuid4())})
    assert result.status_code == 202
    async with sessions() as db:
        assert await dispatch_pending_birth_data_revisions(db) == (0, 0)
        assert str((await db.scalars(select(m.SelfJobV3.id))).one()) == result.json()["generation_id"]
    eid = await author(sessions, wire)
    current = (await client.post(BASE, json={"profile_id": str(pid)})).json()
    assert current["report_id"] == str(eid)
    report = (await client.get(f"{BASE}/{eid}")).json()["report"]
    assert report["status"] == "complete" and report["narrative_version"] == "self_v3"
    assert await archive(sessions) == before
