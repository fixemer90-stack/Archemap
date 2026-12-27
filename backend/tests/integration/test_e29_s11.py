"""Self PDF acceptance: synthetic editions, socket-only migrated PostgreSQL."""

# Russian print labels and Cyrillic pagination samples.
# ruff: noqa: RUF001

import json
from io import BytesIO
from pathlib import Path
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from pypdf import PdfReader
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.security import create_access_token
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2 import router
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.users.models import User
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import URL, key_of, provider, reply
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_access import legacy
from tests.integration.test_e29_s09_progress import BASE, login
from tests.integration.test_e29_s09_switch import active, admit, generate, setup
from workers.tasks.self_jobs import run_self_job


def pages(data: bytes) -> list[str]:
    return [p.extract_text() for p in PdfReader(BytesIO(data)).pages]


async def test_e29_11_01_source(client: httpx.AsyncClient, sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> None:
    source, _, accepted = await setup(sessions)
    old = await admit(sessions, source, uuid4())
    await login(client, sessions, old)
    await generate(sessions, old, accepted, label="Original")
    new = await admit(sessions, source, uuid4())
    jobs = Jobs(sessions)
    with monkeypatch.context() as prepare:
        prepare.setattr(jobs, "publish", AsyncMock())
        await generate(sessions, new, accepted, jobs=jobs, label="Replacement")
    assert await active(sessions, source) == old
    lock = router._lock_report_owner

    async def switch(db: AsyncSession, user_id: UUID, *, retry: bool = False) -> None:
        # Request already dispatched with the old ID; commit the prepared successor before taking the read lock.
        await jobs.publish(new)
        await lock(db, user_id, retry=retry)

    send = AsyncMock(side_effect=AssertionError("unexpected model request"))
    calculate = Mock(side_effect=AssertionError("unexpected recalculation"))
    with monkeypatch.context() as export:
        export.setattr(router, "_lock_report_owner", switch)
        export.setattr("app.modules.astrotype_v2.llm_segments.send_self", send)
        export.setattr("app.chart_engine.ephemeris._compute_real", calculate)
        response = await client.get(f"{BASE}/{old}/pdf")
    assert await active(sessions, source) == new
    assert response.status_code == 200
    text = " ".join(pages(response.content))
    assert text.count("Original") == 10 and "Replacement" not in text
    assert str(old) in response.headers["content-disposition"]
    send.assert_not_called()
    calculate.assert_not_called()


async def test_e29_11_02_access(client: httpx.AsyncClient, sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> None:
    source, _, accepted = await setup(sessions)
    eid = await admit(sessions, source, uuid4())
    await login(client, sessions, eid)
    await generate(sessions, eid, accepted)
    path = f"{BASE}/{eid}/pdf"
    first = await client.get(path)
    assert first.status_code == 200 and first.content.startswith(b"%PDF")
    render = Mock(side_effect=AssertionError("protected content rendered"))
    monkeypatch.setattr(router, "generate_self_pdf", render)
    again = await client.get(path)
    assert again.status_code == 200 and again.content == first.content
    incomplete = await admit(sessions, source, uuid4())

    async def denied(url: str, expected: int) -> None:
        result = await client.get(url)
        assert result.status_code == expected
        assert b"%PDF" not in result.content and "content-disposition" not in result.headers

    await denied(f"{BASE}/{incomplete}/pdf", 409)
    async with sessions.begin() as db:
        await db.execute(update(User).where(User.id == source.user_id).values(is_verified=False))
    await denied(path, 403)
    other, _, _, _ = await legacy(sessions)
    client.cookies.set("access_token", create_access_token(str(other))[0])
    await denied(path, 404)
    client.cookies.clear()
    await denied(path, 401)
    render.assert_not_called()
    assert "no-store" in first.headers.get("cache-control", "")


def normalized(value: str) -> str:
    return " ".join(value.split())


@pytest.fixture
async def publication(
    client: httpx.AsyncClient, sessions: Sessions, tmp_path: Path
) -> tuple[list[dict[str, str]], bytes]:
    source, _, accepted = await setup(sessions)
    eid = await admit(sessions, source, uuid4())
    await login(client, sessions, eid)

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        n = accepted.plan.keys.index(key) + 1 if key else 0
        body = f"Наблюдение {n}. В тишине легче понять, что для вас важно."
        if n == 1:
            body += "\n\n" + "Вы замечаете перемены и берёте время на ответ. " * 165
        if n == 10:
            body += "\n\nКонтрольный финал: «Всё ещё впереди» & <свет>."
        return reply(request, accepted, key, body)

    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=respond)
        await run_self_job(eid, Jobs(sessions), provider())
        assert route.call_count == 11
        detail = (await client.get(f"{BASE}/{eid}")).json()
        async with sessions() as db:
            result = (await db.scalars(select(m.SelfPublicationV3.result).filter_by(edition_id=eid))).one()
        assert detail["report"]["narrative_payload"] == result
        response = await client.get(f"{BASE}/{eid}/pdf")
        assert response.status_code == 200 and route.call_count == 11
    (tmp_path / "edition.pdf").write_bytes(response.content)
    (tmp_path / "detail.json").write_text(json.dumps(detail, ensure_ascii=False), encoding="utf-8")
    print(f"Synthetic snapshot {source.id}; edition {eid}; artifacts {tmp_path}")
    return result["sections"], response.content


def test_e29_11_03_pages(publication: tuple[list[dict[str, str]], bytes]) -> None:
    sections, data = publication
    text = [normalized(page) for page in pages(data)]
    assert sum("перемены" in page for page in text) >= 3
    for n, chapter in enumerate(sections, 1):
        assert any(f"{chapter['title']} Наблюдение {n}." in page for page in text)
    assert any("«Всё ещё впереди» & <свет>." in page for page in text)
    for number, page in enumerate(text, 1):
        assert page.endswith(f"Астротип · {number}")
    assert "Луна · Дом: недостаточно данных" in text[-1]
    assert "Луна · Знак: Лев" in text[-1]


def test_e29_11_04_parity(publication: tuple[list[dict[str, str]], bytes]) -> None:
    sections, data = publication
    assert len(sections) == 10
    body = []
    for number, page in enumerate(pages(data), 1):
        content = normalized(page).removesuffix(f" Астротип · {number}")
        if content.startswith("Карта и расчёты "):
            break
        body.append(content)
    else:
        pytest.fail("missing calculation appendix")
    actual = " ".join(body).removeprefix("Натальный портрет ")

    def compare(text: str) -> None:
        for section in sections:
            expected = normalized(section["title"] + " " + section["body"])
            assert text.startswith(expected), section["key"]
            text = text[len(expected) :].lstrip()
        assert not text

    compare(actual)
    last = normalized(sections[-1]["body"].split("\n\n")[-1])
    assert last and actual.endswith(last)
    with pytest.raises(AssertionError, match=sections[-1]["key"]):
        compare(actual.removesuffix(last))
