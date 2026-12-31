# Russian public labels.
# ruff: noqa: RUF001
import asyncio
import json
import re
from io import BytesIO
from pathlib import Path
from typing import Any
from uuid import uuid4

import httpx
import pytest
import respx
from pypdf import PdfReader
from sqlalchemy import select

from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.self_calculation_labels import calculation_rows
from app.modules.astrotype_v2.self_jobs import Jobs
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import URL, provider
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_progress import BASE
from workers.tasks.self_jobs import run_self_job


@pytest.mark.parametrize(
    "case",
    [
        "legacy_expert",
        "legacy_ru",
        "cap2",
        "cap3",
        "repair",
        "stall",
        "full",
        "repair_timeout",
        "order",
        "refine",
        "reject",
        "timeout",
        "restart",
        "switch",
        "short",
        "pdf",
    ],
)
async def test_expert_job(
    sessions: Sessions, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, case: str, tmp_path: Path
) -> None:
    from unittest.mock import Mock

    from app.config import settings
    from tests.integration.test_e29_refinement import BODY
    from tests.integration.test_e29_s04 import legacy
    from tests.integration.test_e29_s14 import activate, profile

    monkeypatch.setenv("SELF_V3_EXPERT_ENABLED", "true")
    monkeypatch.setattr(settings, "LLM_MODEL", "mock")
    monkeypatch.setattr(settings, "BIRTH_DATA_REFINEMENT_ENABLED", True)
    monkeypatch.setattr("celery.app.task.Task.apply_async", Mock(side_effect=AssertionError))
    from app.modules.astrotype_v2 import self_expert

    cap = int(case[-1]) if case.startswith("cap") else 4
    monkeypatch.setenv("SELF_V3_CALLS", str(cap))
    old = case in ("legacy_expert", "legacy_ru")
    expected_prompt = {"legacy_expert": self_expert.PROMPT, "legacy_ru": self_expert.RUSSIAN}.get(
        case, "self_expert_repair_v1"
    )
    if old:
        monkeypatch.setattr("app.modules.astrotype_v2.self_admission.NEW_EXPERT", expected_prompt)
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
        assert job.policy["prompt"] == expected_prompt
        assert job.policy["calls"] == (2 if old else cap)
        eid = job.edition_id
    monkeypatch.delenv("SELF_V3_EXPERT_ENABLED")
    source = "# Решение\r\n\r\n##Тема\r\n\r\nВажноо подумать.  "
    if case == "pdf":
        source = (
            "# Решение\n\nВы замечаете паузу.\n\nВажноо подумать.\n\n"
            "## Тема\n\nПервый шаг.\n\n### В общем деле\n\nДайте себе время.\n\n"
            "## Тема\n\nДругой шаг.\n\n### В разговоре\n\nСпросите о сроке."
        )
    partial = case in ("repair", "stall", "full", "repair_timeout")
    if partial:
        source += "\n\nДайте — время."
    calls = []

    def respond(request: httpx.Request) -> httpx.Response:
        data = json.loads(request.content)
        calls.append(data)
        if len(calls) == 2 and case == "timeout":
            raise httpx.ReadTimeout("unknown")
        content = (
            source
            if len(calls) == 1
            else "{}"
            if case in {"reject", "cap2", "cap3"}
            else json.dumps(
                dict(
                    version="proof_v2",
                    title_hint=None,
                    corrections=[dict(block_id=3, original="Важноо", replacement="Важно", reason="typo")],
                )
            )
        )
        if partial and len(calls) > 1:
            index = len(calls) - int(case == "full")
            good = dict(block_id=3, original="Важноо", replacement="Важно", reason="typo")
            bad = dict(block_id=4, original="Дайте — время", replacement="Уделите время", reason="grammar")
            fixed = dict(block_id=4, original="Дайте", replacement="Уделите", reason="grammar")
            if index > 2 and case == "repair_timeout":
                raise httpx.ReadTimeout("unknown")
            content = (
                "{}"
                if index == 1
                else json.dumps(
                    dict(
                        version="proof_v2",
                        title_hint=None,
                        corrections=[good, bad] if index == 2 or case == "stall" else [fixed],
                    )
                )
            )
        return httpx.Response(
            200,
            json={
                "choices": [{"finish_reason": "length" if case == "short" else "stop", "message": {"content": content}}]
            },
        )

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        if case in ("restart", "switch"):
            with monkeypatch.context() as mp:
                if case == "restart":
                    from contextlib import nullcontext

                    await run_self_job(eid, Jobs(sessions), provider(), admission=lambda: nullcontext(not calls))
                else:
                    from sqlalchemy.ext.asyncio import AsyncSession

                    from app.modules.astrotype_v2 import self_publication

                    switch = self_publication._switch

                    async def crash(db: AsyncSession, ed: m.SelfEditionV3, current: m.SelfJobV3) -> bool:
                        assert await switch(db, ed, current)
                        await db.flush()
                        raise RuntimeError("rollback after publication insert")

                    mp.setattr(self_publication, "_switch", crash)
                    with pytest.raises(RuntimeError):
                        await run_self_job(eid, Jobs(sessions), provider())
                assert len(calls) == (1 if case == "restart" else 2)
                async with sessions() as db:
                    assert not await db.scalar(select(m.SelfPublicationV3.id))
                    assert not await db.scalar(select(m.SelfActiveV3.id))
                    assert len(list(await db.scalars(select(m.SelfChapterV3.id)))) == len(calls)
                pending = (await client.get(f"{BASE}/{eid}")).json()
                assert pending["report"]["narrative_payload"] is None
                assert pending["progress"]["status"] in {"deterministic_ready", "narrative_generating"}
        if partial:
            from contextlib import nullcontext

            await run_self_job(eid, Jobs(sessions), provider(), admission=lambda: nullcontext(len(calls) < 2))
            assert len(calls) == 2
            pending_detail = (await client.get(f"{BASE}/{eid}")).json()
            assert pending_detail["report"]["narrative_payload"] is None
            assert pending_detail["progress"]["status"] in {"deterministic_ready", "narrative_generating"}
            async with sessions() as db:
                assert not await db.scalar(select(m.SelfPublicationV3.id))
        await asyncio.gather(*(run_self_job(eid, Jobs(sessions), provider()) for _ in range(2)))
        await run_self_job(eid, Jobs(sessions), provider())
        from sqlalchemy import update

        from app.core.security import create_access_token
        from app.modules.users.models import User
        from tests.integration.test_e29_s04 import owner
        from tests.integration.test_e29_s09_openapi import DETAIL, check

        monkeypatch.setattr("app.modules.astrotype_v2.self_expert.review_local", Mock(side_effect=AssertionError))
        detail = check(await client.get(f"{BASE}/{eid}"), DETAIL, 200)
        assert detail == check(await client.get(f"{BASE}/{eid}"), DETAIL, 200)
        if case == "pdf":
            (tmp_path / "detail.json").write_bytes(json.dumps(detail, ensure_ascii=False).encode())
            pdf = await client.get(f"{BASE}/{eid}/pdf")
            assert pdf.status_code == 200
            (tmp_path / "report.pdf").write_bytes(pdf.content)
            _check_pdf(detail["report"], pdf.content)
        async with sessions.begin() as db:
            foreign, _ = await owner(db)
            await db.execute(update(User).where(User.id == foreign).values(is_verified=True))
        client.cookies.clear()
        client.cookies.set("access_token", create_access_token(str(foreign))[0])
        assert (await client.get(f"{BASE}/{eid}")).status_code == 404
        if case == "pdf":
            assert (await client.get(f"{BASE}/{eid}/pdf")).status_code == 404
        client.cookies.clear()
        client.cookies.set("access_token", create_access_token(str(uid))[0])
        assert len(calls) == (
            4 if case == "full" else 3 if partial or case in {"reject", "cap3"} else 1 if case == "short" else 2
        )
        if partial:
            retry = json.loads(calls[-1]["messages"][1]["content"])
            assert [b["id"] for b in retry["blocks"]] == [4]
            if case == "full":
                assert len(json.loads(calls[2]["messages"][1]["content"])["blocks"]) == 4
    russian = case != "legacy_expert"
    assert ("профессиональные термины" in calls[0]["messages"][0]["content"]) == russian
    chart_data = json.loads(calls[0]["messages"][1]["content"])
    assert ("Солнце" in str(chart_data)) == russian
    assert ("Sun" in str(chart_data)) != russian
    if len(calls) == 2:
        assert ("в Деве" in calls[1]["messages"][0]["content"]) == russian
    assert "response_format" not in calls[0]
    assert set(json.loads(calls[0]["messages"][1]["content"])) == {"facts", "limits", "units"}
    if len(calls) == 2:
        assert set(json.loads(calls[1]["messages"][1]["content"])) == {"blocks", "title_candidate"}
        assert calls[1]["response_format"] == {"type": "json_object"}
    async with sessions() as db:
        saved = await db.scalar(select(m.SelfPublicationV3.result).filter_by(edition_id=eid))
        if case in ("short", "timeout", "repair_timeout"):
            assert saved is None and detail["progress"]["status"] == "narrative_failed"
            return
        assert saved and saved == detail["report"]["narrative_payload"]
        if partial:
            assert saved["blocks"][2]["text"] == "Важно подумать.  "
            assert saved["blocks"][3]["text"] == ("Дайте — время." if case == "stall" else "Уделите — время.")
        elif case == "pdf":
            assert saved["blocks"][2]["text"] == "Важно подумать."
        else:
            assert saved["title"] == "Решение" and saved["outline"]["chapters"][0]["heading_id"] == 2
            assert saved["blocks"][-1]["text"] == (
                "Важноо подумать.  " if case in {"reject", "cap2", "cap3"} else "Важно подумать.  "
            )
        rows = {c.chapter_key: c for c in await db.scalars(select(m.SelfChapterV3).filter_by(edition_id=eid))}
        assert rows["expert"].body == source and rows["proof"].provenance["rejected"] == (
            partial or case in {"reject", "cap2", "cap3"}
        )
        assert len(rows) == len(calls)
        if partial:
            assert rows["proof"].provenance["pending"]
        assert detail["progress"]["status"] == "complete"
        assert (await Jobs(sessions).prepare(eid))[1] == ()
        assert await Jobs(sessions).claim(eid, "proof_retry2") is None
    if case == "refine":
        assert (await client.get(path + "/" + resp.json()["revision_id"])).json()["status"] == "ready"


def _check_pdf(report: dict[str, Any], data: bytes) -> None:
    payload = report["narrative_payload"]
    blocks = payload["blocks"]
    outline = payload["outline"]
    assert outline["introduction"] == [2, 3]
    assert [c["heading_id"] for c in outline["chapters"]] == [4, 8]
    assert blocks[3]["text"] == blocks[7]["text"] == "Тема"
    reader = PdfReader(BytesIO(data))
    assert reader.metadata and reader.metadata.title == payload["title"]
    bookmarks = reader.outline[1]
    assert isinstance(bookmarks, list)
    for i, chapter in enumerate(outline["chapters"]):
        heading, children = bookmarks[2 * i : 2 * i + 2]
        assert not isinstance(heading, list) and heading.title == blocks[chapter["heading_id"] - 1]["text"]
        assert isinstance(children, list) and len(children) == 1
        assert children[0].title == blocks[chapter["subsections"][0]["heading_id"] - 1]["text"]
    text = " ".join(re.sub(r"Астротип · \d+", "", page.extract_text()) for page in reader.pages)
    prose, appendix = text.split("Карта и расчёты")
    assert prose.strip().splitlines() == [block["text"] for block in blocks]
    rows = calculation_rows(report["deterministic_payload"])
    assert rows and appendix.split("Как читать обозначения")[0].split() == " ".join(rows).split()


def test_expert_pdf_without_chapters() -> None:
    from app.modules.astrotype_v2.pdf import generate_self_pdf
    from app.modules.astrotype_v2.self_markdown import parse_local

    source = 'Слова <a href="https://example.invalid">здесь</a> & сейчас.'
    doc = parse_local(source)
    assert not doc.outline.chapters and doc.outline.title_id is None
    payload = dict(title=doc.title, blocks=doc.wire(), outline=doc.outline.model_dump(mode="json"))
    data = generate_self_pdf(dict(narrative_payload=payload, deterministic_payload=dict(facts=[], limitations=[])))
    page = PdfReader(BytesIO(data)).pages[0]
    assert not page.annotations
    assert page.extract_text().startswith(f"Натальный портрет личности\n{source}")
