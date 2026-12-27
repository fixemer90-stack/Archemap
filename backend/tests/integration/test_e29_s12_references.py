"""Self V3: isolated checks for writer, publication and historical reads."""

# ruff: noqa: RUF001  # Russian prose with literal Latin reference labels.
import json
from uuid import uuid4

import httpx
import pytest
import respx
from sqlalchemy import select

from app.modules.astrotype_v2 import llm_segments, report_assembler
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.self_jobs import Jobs
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import URL, failed, key_of, provider, reply, saved
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_progress import BASE, login
from tests.integration.test_e29_s09_switch import active, admit, generate, setup
from tests.integration.test_e29_s11 import pages
from workers.tasks.self_jobs import run_self_job

BAD = "Марс в трине к Луне (f1), оппозиция Марса к Сатурну (f2)."
GOOD = "  Юпитер (F3). Клавиша (f3).\n\nВы можете выбрать иной путь.  "


async def test_e29_12_13_repair(client: httpx.AsyncClient, sessions: Sessions) -> None:
    source, old, accepted = await setup(sessions)
    eid = await admit(sessions, source, uuid4())
    await login(client, sessions, eid)
    requests: list[bytes] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        if key != "action":
            return reply(request, accepted, key, f"Synthetic {key}.")
        requests.append(request.content)
        return reply(request, accepted, key, BAD if len(requests) == 1 else GOOD)

    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=respond)
        await run_self_job(eid, Jobs(sessions), provider(), retry_after={})
        before = await saved(sessions, eid)
        assert "action" not in before and await active(sessions, source) == old
        row = await failed(sessions, eid, "action")
        assert row.error_code == "internal_reference" and row.lease_token
        await run_self_job(eid, Jobs(sessions), provider(), retry_after={"action": row.lease_token})
        assert len(requests) == 2
        original, repair = [json.loads(data)["messages"] for data in requests]
        assert original[1:] == repair[1:] and "служебные ссылки" in repair[0]["content"]
        assert "draft" not in json.loads(repair[1]["content"])
        after = await saved(sessions, eid)
        assert after.pop("action")[2] == GOOD and after == before
        assert await active(sessions, source) == eid
        path = f"{BASE}/{eid}"
        detail = (await client.get(path)).json()["report"]["narrative_payload"]
        assert [s["body"] for s in detail["sections"] if s["key"] == "action"] == [GOOD]
        pdf = await client.get(path + "/pdf")
        text = " ".join(pages(pdf.content))
        assert "(F3)" in text and "(f3)" in text and "(f1)" not in text and "(f2)" not in text
        assert route.call_count == 12


@pytest.mark.parametrize("historical", [False, True], ids=["publication", "history"])
async def test_e29_12_13_boundaries(
    client: httpx.AsyncClient, sessions: Sessions, monkeypatch: pytest.MonkeyPatch, historical: bool
) -> None:
    source, old, accepted = await setup(sessions)
    eid = await admit(sessions, source, uuid4())
    await login(client, sessions, eid)
    # Simulate previously accepted rows without changing immutable stored artifacts.
    with monkeypatch.context() as legacy:
        legacy.setattr(llm_segments, "check_self_prose", lambda *a, **kw: ())
        if historical:
            legacy.setattr(report_assembler, "check_self_prose", lambda *a, **kw: ())
        await generate(sessions, eid, accepted, label=BAD)
    async with sessions() as db:
        result = await db.scalar(select(m.SelfPublicationV3.result).filter_by(edition_id=eid))
        if not historical:
            assert result is None and await active(sessions, source) == old
            assert await db.scalar(select(m.SelfJobV3.stop_reason).filter_by(edition_id=eid)) == "publication_rejected"
            return
        assert result and BAD in result["sections"][0]["body"]
    with respx.mock(assert_all_mocked=True) as mock:
        statuses = []
        for suffix in ("", "/pdf"):
            response = await client.get(f"{BASE}/{eid}{suffix}")
            statuses.append(response.status_code)
            assert response.content == b'{"detail":"Report operation not available"}'
        assert statuses == [409, 409] and not mock.calls
    async with sessions() as db:
        assert await db.scalar(select(m.SelfPublicationV3.result).filter_by(edition_id=eid)) == result
