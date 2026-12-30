# Russian public labels.
# ruff: noqa: RUF001
import asyncio
import json
from pathlib import Path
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


def test_person_migration(private_pg: dict[str, str]) -> None:
    from tests.integration.test_e29_s04 import command, fresh, migrate

    env = fresh(private_pg, "person_checkpoint")
    for target, down, exists in (
        ("e30s010002", False, False),
        ("e30s010003", False, True),
        ("e30s010002", True, False),
        ("head", False, True),
    ):
        migrate(env, target, down=down)
        state = command(
            env,
            "psql",
            "-XAtc",
            "SELECT to_regclass('self_v3_research') IS NOT NULL, to_regclass('self_v3_person') IS NOT NULL",
        )
        assert state.strip() == ("t|t" if exists else "t|f")


@pytest.mark.parametrize("person,named", [(False, False), (True, False), (True, True)])
@pytest.mark.parametrize("fallback", [True, False])
async def test_five(
    sessions: Sessions,
    fallback: bool,
    person: bool,
    named: bool,
    client: httpx.AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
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
                "calls": 8 + int(fallback) + int(person),
                "prompt": "self_chapter_v3_named"
                if named
                else "self_chapter_v3_person"
                if person
                else "self_chapter_v3_five",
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
        assert len(book) == 5 and "limits" in data
        if not context:
            context.update(data)
        if person and "portrait" in data:
            assert data["portrait"] == "Personal synthesis" and "research" not in data
            assert data["book"] == context["book"] and data["limits"] == context["limits"]
            if "chapter_plan" in data:
                rows = data["reference"]["facts"]
                if named:
                    assert [{k: v for k, v in row.items() if k != "ref"} for row in rows] == context["facts"]
                    assert len({row["ref"] for row in rows}) == len(rows)
                else:
                    assert rows == context["facts"]
        else:
            assert data["facts"] and all(data[k] == v for k, v in context.items())
        answer: dict[str, object]
        if "research" in data:
            assert person and data["research"] == "Private study"
            seen.append("person")
            answer = {"portrait": "Personal synthesis"}
        elif "portrait" not in data:
            seen.append("research")
            answer = {"portrait": "Private study"}
        elif "chapter_plan" not in data:
            seen.append("plan")
            assert data["portrait"] == ("Personal synthesis" if person else "Private study")
            plan = {k: "Idea " + k for k in book}
            answer = plan if fallback else {"chapter_plan": plan}
        elif "chapters" not in data:
            part = data["key"]
            assert ("опытный психолог" if person else "опытного психолога") in sys["content"] and len(
                data["chapter_plan"]
            ) == 5
            seen.append(part)
            sections = {k: "Original " + k for k in book[part]["sections"]}
            if fallback and part == "part3" and seen.count(part) == 1:
                sections.pop("action")
            answer = {"sections": sections}
            if person and part in ("part1", "part3"):
                assert "notes" in sys["content"]
                index = next(
                    row["ref"] if named else i
                    for i, row in enumerate(data["reference"]["facts"], 1)
                    if row.get("body") == "Moon" and row.get("property") == "sign"
                )
                topic = "core" if part == "part1" else "action"
                answer["notes"] = {
                    topic: {"quote": "Original " + topic, "facts": [index], "link": "Один из вариантов прочтения."}
                }
                if named and part == "part1":
                    answer["sections"] = {**sections, "notes": answer["notes"]}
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
        stages = ("research", "person") if person else ("research", "")
        for stage in stages if fallback else ():
            from app.modules.astrotype_v2.llm_segments import send_self

            jobs = Jobs(sessions)
            assert (await jobs.prepare(eid))[1] == (stage,)
            if stage == "person":
                assert not await jobs.claim(eid, "")
            token = await jobs.claim(eid, stage)
            assert token
            req = await jobs.intent(eid, stage, token)
            assert req
            segment = await send_self(provider(), req, limit_bytes=100000, record=lambda _: None)
            assert await jobs.finish(eid, stage, token, segment)
        assert not await Jobs(sessions).claim(eid, "core")
        await asyncio.gather(*(run_self_job(eid, Jobs(sessions), provider()) for _ in range(2)))
        await run_self_job(eid, Jobs(sessions), provider())
        prefix = ["research", "person", "plan"] if person else ["research", "plan"]
        assert seen[: len(prefix)] == prefix and seen[-1] == "edit", seen
        assert seen.count("part3") == 1 + int(fallback) and route.call_count == 8 + int(fallback) + int(person)
    async with sessions() as db:
        result = await self_response(db, source.user_id, eid, "detail")
        assert result["progress"]["ready_segments"] == 10
        payload = result["report"]["narrative_payload"]
        assert payload == await db.scalar(select(m.SelfPublicationV3.result).filter_by(edition_id=eid))
        assert "Private study" not in json.dumps(payload) and "Personal synthesis" not in json.dumps(
            result, default=str
        )
        if person:
            assert await db.scalar(select(m.SelfPersonV1.portrait).filter_by(edition_id=eid)) == "Personal synthesis"
            assert await db.scalar(select(m.SelfResearchV1.portrait).filter_by(edition_id=eid)) == "Private study"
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
    assert "Private study" not in text and "Personal synthesis" not in text
    from tests.integration.test_e29_s09_openapi import DETAIL, check

    check(detail, DETAIL, 200)
    notes = [s for s in payload["sections"] if "basis" in s]
    if not person:
        assert not notes and "На чём основана интерпретация" not in text
        return
    assert [s["key"] for s in notes] == (["core", "action"] if fallback else ["core"])
    (tmp_path / "person.pdf").write_bytes(pdf.content)
    (tmp_path / "person.json").write_bytes(detail.content)
    clean = " ".join(text.split())
    appendix = clean.split("На чём основана интерпретация")[1].split("Карта и расчёты")[0]
    for section in notes:
        assert "Луна · Знак: Лев" in section["basis"] and "Один из вариантов прочтения." in section["basis"]
        assert section["title"] in appendix and " ".join(section["basis"].split()) in appendix


@pytest.mark.parametrize(
    "person,case",
    [(p, c) for p in (False, True) for c in ("order", "refine", "partial", "unknown", "reserved")]
    + [(True, "unknown_person")],
)
async def test_five_admission(
    sessions: Sessions, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, case: str, person: bool
) -> None:
    from unittest.mock import Mock

    from app.config import settings
    from tests.integration.test_e29_refinement import BODY
    from tests.integration.test_e29_s04 import legacy
    from tests.integration.test_e29_s14 import activate, profile

    monkeypatch.setenv("SELF_V3_FIVE_ENABLED", "true")
    monkeypatch.setenv("SELF_V3_PERSON_ENABLED", str(person))
    if case == "reserved":
        monkeypatch.setenv("SELF_V3_CALLS", "9" if person else "8")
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
        assert (
            job.policy["prompt"] == ("self_chapter_v3_named" if person else "self_chapter_v3_five")
            and job.policy["editor"] == "self_edit_v1"
        )
        eid = job.edition_id
        assert job.policy["parallel"] == 5
    monkeypatch.delenv("SELF_V3_FIVE_ENABLED")
    monkeypatch.delenv("SELF_V3_PERSON_ENABLED")
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        data = json.loads(json.loads(request.content)["messages"][1]["content"])
        key = data.get("key")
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
        elif "research" in data:
            calls.append("person")
            if case == "unknown_person":
                raise httpx.ReadTimeout("synthetic")
            answer = {"portrait": "personal"}
        elif "portrait" in data:
            assert data["portrait"] == ("personal" if person else "private")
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
    if case == "unknown_person":
        assert calls == ["study", "person"]
        async with sessions() as db:
            assert await db.scalar(select(m.SelfResearchV1.id))
            assert not await db.scalar(select(m.SelfPersonV1.id))
            assert not await db.scalar(select(m.SelfPublicationV3.id))
        return
    prefix = ["study", "person", "plan"] if person else ["study", "plan"]
    assert calls[: len(prefix)] == prefix
    detail = (await client.get(f"{BASE}/{eid}")).json()
    if case in ("partial", "reserved"):
        attempts = 1 if case == "reserved" else 3
        assert len(calls) == 6 + int(person) + attempts and calls.count("part5") == attempts and "editor" not in calls
        assert detail["progress"]["status"] == "partial" and detail["progress"]["ready_segments"] == 8
        assert [x["key"] for x in detail["report"]["missing_sections"]] == ["blindspots", "potential"]
        assert len(detail["report"]["narrative_payload"]["sections"]) == 8
        return
    assert len(calls) == 8 + int(person) and calls[-1] == "editor"
    if case == "unknown":
        async with sessions() as db:
            assert await db.scalar(select(m.SelfEditV1.status)) == "unknown"
            assert not await db.scalar(select(m.SelfPublicationV3.id))
        return
    assert detail["progress"]["status"] == "complete" and len(detail["report"]["narrative_payload"]["sections"]) == 10
    if case == "refine":
        result = (await client.get(path + "/" + resp.json()["revision_id"])).json()
        assert result["status"] == "ready" and result["report_id"] == str(eid)
