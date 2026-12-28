import asyncio
import json
from uuid import uuid4

import httpx
import pytest
import respx
from sqlalchemy import select

from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.astrotype_v2.self_reader import self_response
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import POLICY, URL, provider
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_progress import BASE, login
from tests.integration.test_e29_s09_switch import setup
from tests.integration.test_e29_s11 import pages
from workers.tasks.self_jobs import run_self_job


@pytest.mark.parametrize("fallback", [True, False])
async def test_five(
    sessions: Sessions, fallback: bool, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    source, _, _ = await setup(sessions)
    async with sessions.begin() as db:
        eid = await AstrotypeV2Repository(db).admit_self_job(
            user_id=source.user_id,
            profile_id=source.profile_id,
            snapshot_id=source.id,
            request_id=uuid4(),
            quota=1,
            policy={
                **POLICY,
                "parallel": 5,
                "calls": 9 if fallback else 8,
                "prompt": "self_chapter_v3_five",
                "editor": "self_edit_v1",
            },
        )
    await login(client, sessions, eid)
    seen: list[str] = []
    context: dict[str, object] = {}

    def respond(req: httpx.Request) -> httpx.Response:
        sys, usr = json.loads(req.content)["messages"]
        data = json.loads(usr["content"])
        book = data["book"]
        assert len(book) == 5 and data["facts"] and "limits" in data
        if not context:
            context.update(data)
        assert all(data[k] == v for k, v in context.items())
        answer: dict[str, object]
        if "portrait" not in data:
            seen.append("research")
            answer = {"portrait": "Private study"}
        elif "chapter_plan" not in data:
            seen.append("plan")
            assert data["portrait"] == "Private study"
            plan = {k: "Idea " + k for k in book}
            answer = plan if fallback else {"chapter_plan": plan}
        elif "chapters" not in data:
            part = data["part"]
            assert "опытного психолога" in sys["content"] and len(data["chapter_plan"]) == 5
            seen.append(part)
            sections = {k: "Original " + k for k in book[part]["sections"]}
            if fallback and part == "part3" and seen.count(part) == 1:
                sections.pop("action")
            answer = {"sections": sections}
        else:
            seen.append("edit")
            assert [x["key"] for x in data["chapters"]] == [k for part in book.values() for k in part["sections"]]
            answer = {
                "version": "self_edit_v1",
                "changes": [{"key": "action", "before": "original" if fallback else "Original", "after": "Edited"}],
            }
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}],
                "usage": {"prompt_tokens": 10, "completion_tokens": 10, "total_tokens": 20},
            },
        )

    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=respond)
        assert not await Jobs(sessions).claim(eid, "")
        for stage in ("research", "") if fallback else ():
            from app.modules.astrotype_v2.llm_segments import send_self

            jobs = Jobs(sessions)
            assert (await jobs.prepare(eid))[1] == (stage,)
            token = await jobs.claim(eid, stage)
            assert token
            req = await jobs.intent(eid, stage, token)
            assert req
            segment = await send_self(provider(), req, limit_bytes=100000, record=lambda _: None)
            assert await jobs.finish(eid, stage, token, segment)
        assert not await Jobs(sessions).claim(eid, "core")
        await asyncio.gather(*(run_self_job(eid, Jobs(sessions), provider()) for _ in range(2)))
        await run_self_job(eid, Jobs(sessions), provider())
        assert seen[:2] == ["research", "plan"] and seen[-1] == "edit", seen
        assert seen.count("part3") == 1 + int(fallback) and route.call_count == 8 + int(fallback)
    async with sessions() as db:
        result = await self_response(db, source.user_id, eid, "detail")
        assert result["progress"]["ready_segments"] == 10
        payload = result["report"]["narrative_payload"]
        assert payload == await db.scalar(select(m.SelfPublicationV3.result).filter_by(edition_id=eid))
        assert "Private study" not in json.dumps(payload)
        assert payload["sections"][5]["body"] == ("Original action" if fallback else "Edited action")
        row = await db.scalar(select(m.SelfEditV1).filter_by(edition_id=eid))
        assert row and row.status == ("failed" if fallback else "accepted")
    from unittest.mock import Mock

    monkeypatch.setattr(
        "app.modules.astrotype_v2.self_editor.Manuscript.apply",
        Mock(side_effect=AssertionError("replayed editor during GET")),
    )
    detail = await client.get(f"{BASE}/{eid}")
    assert detail.status_code == 200 and detail.json()["report"]["narrative_payload"] == payload
    pdf = await client.get(f"{BASE}/{eid}/pdf")
    assert pdf.status_code == 200
    text = " ".join(pages(pdf.content))
    assert all(section["body"] in text for section in payload["sections"])
    assert "Private study" not in text


@pytest.mark.parametrize("case", ["order", "refine", "partial", "unknown", "reserved"])
async def test_five_admission(
    sessions: Sessions, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, case: str
) -> None:
    from unittest.mock import Mock

    from app.config import settings
    from tests.integration.test_e29_refinement import BODY
    from tests.integration.test_e29_s04 import legacy
    from tests.integration.test_e29_s14 import activate, profile

    monkeypatch.setenv("SELF_V3_FIVE_ENABLED", "true")
    if case == "reserved":
        monkeypatch.setenv("SELF_V3_CALLS", "8")
    monkeypatch.setattr(settings, "LLM_MODEL", "mock")
    monkeypatch.setattr(settings, "BIRTH_DATA_REFINEMENT_ENABLED", True)
    monkeypatch.setattr("celery.app.task.Task.apply_async", Mock(side_effect=AssertionError))
    uid, pid = await profile(client, sessions)
    path = f"/api/v1/profiles/{pid}/birth-data-refinements"
    if case == "refine":
        async with sessions.begin() as db:
            await legacy(db, (uid, pid), True)
    await activate(sessions)
    if case == "refine":
        resp = await client.post(path, json=BODY, headers={"Idempotency-Key": str(uuid4())})
    else:
        resp = await client.post(BASE, json={"profile_id": str(pid), "request_id": str(uuid4())})
    assert resp.status_code == 202
    async with sessions() as db:
        job = (await db.scalars(select(m.SelfJobV3))).one()
        assert job.policy["prompt"] == "self_chapter_v3_five" and job.policy["editor"] == "self_edit_v1"
        eid = job.edition_id
        assert job.policy["parallel"] == 5
    monkeypatch.delenv("SELF_V3_FIVE_ENABLED")
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        data = json.loads(json.loads(request.content)["messages"][1]["content"])
        key = data.get("part")
        answer: dict[str, object]
        if key:
            calls.append(key)
            sections = {k: "Original " + k for k in data["book"][key]["sections"]}
            if key == "part5" and case in ("partial", "reserved"):
                sections.pop("potential")
            answer = {"sections": sections}
        elif "chapters" in data:
            calls.append("editor")
            if case == "unknown":
                raise httpx.ReadTimeout("synthetic")
            answer = {"version": "self_edit_v1", "changes": []}
        elif "portrait" in data:
            calls.append("plan")
            answer = {"chapter_plan": {p: "Plan: " + p for p in data["book"]}}
        else:
            calls.append("study")
            answer = {"portrait": "private"}
        return httpx.Response(
            200, json={"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(answer)}}]}
        )

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        for _ in range(2):
            await run_self_job(eid, Jobs(sessions), provider())
    assert calls[:2] == ["study", "plan"]
    detail = (await client.get(f"{BASE}/{eid}")).json()
    if case in ("partial", "reserved"):
        attempts = 1 if case == "reserved" else 3
        assert len(calls) == 6 + attempts and calls.count("part5") == attempts and "editor" not in calls
        assert detail["progress"]["status"] == "partial" and detail["progress"]["ready_segments"] == 8
        assert [x["key"] for x in detail["report"]["missing_sections"]] == ["blindspots", "potential"]
        assert len(detail["report"]["narrative_payload"]["sections"]) == 8
        return
    assert len(calls) == 8 and calls[-1] == "editor"
    if case == "unknown":
        async with sessions() as db:
            assert await db.scalar(select(m.SelfEditV1.status)) == "unknown"
            assert not await db.scalar(select(m.SelfPublicationV3.id))
        return
    assert detail["progress"]["status"] == "complete" and len(detail["report"]["narrative_payload"]["sections"]) == 10
    if case == "refine":
        result = (await client.get(path + "/" + resp.json()["revision_id"])).json()
        assert result["status"] == "ready" and result["report_id"] == str(eid)
