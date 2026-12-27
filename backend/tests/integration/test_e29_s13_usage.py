from __future__ import annotations

from collections import Counter
from uuid import UUID

import httpx
import pytest
import respx
from sqlalchemy import select

from app.config import settings
from app.modules.astrotype_v2.models import SelfAttemptV3 as Attempt
from app.modules.astrotype_v2.self_jobs import Jobs
from tests.integration.test_e29_s04 import private_pg as private_pg
from tests.integration.test_e29_s08_worker import URL, Factory, key_of, provider, reply, seed
from tests.integration.test_e29_s08_worker import factory as factory
from tests.integration.test_e29_s08_worker import worker_url as worker_url
from workers.tasks.self_jobs import run_self_job


@pytest.fixture(autouse=True)
def enable_test_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)


async def test_e29_13_05_usage_per_attempt(factory: Factory) -> None:
    eid, accepted = await seed(factory)
    sent: Counter[str] = Counter()
    expected: dict[tuple[str, int], dict[str, int]] = {}

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        sent[key] += 1
        count = len(expected) + 1
        usage = {"prompt_tokens": count, "completion_tokens": 2, "total_tokens": count + 2}
        expected[key, sent[key]] = usage
        body = "" if key == "core" and sent[key] == 1 else "A possible reading."
        payload = reply(request, accepted, key, body).json()
        return httpx.Response(200, json={**payload, "usage": {**usage, "private": "ignored"}})

    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=respond)
        await run_self_job(eid, Jobs(factory), provider())
        await run_self_job(eid, Jobs(factory), provider())
        assert route.call_count == len(accepted.plan.keys) + 2
    async with factory() as db:
        rows = (await db.scalars(select(Attempt).where(Attempt.edition_id == eid))).all()
    assert len(rows) == len(expected)
    assert sorted(row.status for row in rows if row.chapter_key == "core") == ["failed", "succeeded"]
    ids: set[UUID] = set()
    for row in rows:
        data = row.usage or {}
        assert data.get("provider_usage") == {
            "http_attempts": 1,
            "responses_with_usage": 1,
            "responses_without_usage": 0,
            **expected[row.chapter_key, row.number],
        }
        ids.add(UUID(data["transport_attempt_id"]))
    assert len(ids) == len(rows)


@pytest.mark.parametrize("case", ["missing", "invalid", "timeout"])
async def test_e29_13_05_unknown_is_not_zero(factory: Factory, case: str) -> None:
    eid, _ = await seed(factory)
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL)
        if case == "timeout":
            route.mock(side_effect=httpx.ReadTimeout("ignored"))
        else:
            invalid = {"prompt_tokens": 9, "completion_tokens": 2, "total_tokens": 7}
            route.respond(200, json={"choices": [], "usage": invalid if case == "invalid" else None})
        await run_self_job(eid, Jobs(factory), provider())
        assert route.call_count == 1
    async with factory() as db:
        row = (await db.scalars(select(Attempt).where(Attempt.edition_id == eid))).one()
        assert row.status == ("unknown" if case == "timeout" else "failed")
        assert row.usage and row.usage["scope"]
        assert row.usage["provider_usage"] == {
            "http_attempts": 1,
            "responses_with_usage": 0,
            "responses_without_usage": int(case != "timeout"),
        }
