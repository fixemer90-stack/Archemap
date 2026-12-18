"""Read and confirm through the mounted Tarot API on socket-only services."""

import asyncio
import json
import os
import signal
import sys
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import date, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.core.security import create_access_token
from app.infrastructure.database import engine
from app.infrastructure.redis import get_redis_client
from app.main import app
from app.modules.auth.service import AuthService
from app.modules.charts.service import ChartService
from app.modules.profiles.models import PersonProfile
from app.modules.tarot import repository, schemas, service
from app.modules.tarot.draw import draw
from app.modules.tarot.interpret import interpret
from app.modules.tarot.models import TarotAttempt, TarotContext, TarotJournal, TarotReading, TarotRequest
from app.modules.tarot.prompts import PROMPT_VERSION, build_saved_messages
from app.modules.tarot.worker import Lease, claim, mark_dispatch, settle
from app.modules.users.models import User
from tests.integration.test_tarot_provider import ENDPOINTS, _reply
from tests.integration.test_tarot_storage import _graph, _owner, _profile, _reading
from tests.unit.test_tarot_guidebook_runtime import _build

pytest_plugins = ("tests.integration.test_tarot_storage",)
BASE = "/api/v1/tarot"
ORIGIN = "http://localhost:3000"


@pytest.fixture(autouse=True)
async def api_sockets(tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[None]:
    # Closing connections leaves the pool lock bound to the previous test loop.
    monkeypatch.setattr("app.infrastructure.redis._client", None)
    assert tarot_session.bind is not None
    assert os.environ.get("E27_STORAGE_TEST_URL") == settings.DATABASE_URL
    assert settings.REDIS_URL.startswith("unix://") and "/e27-" in settings.REDIS_URL
    yield
    await engine.dispose()
    await get_redis_client().aclose()


@pytest.fixture(autouse=True)
def beat_only(monkeypatch: pytest.MonkeyPatch) -> None:
    # Keep beat recovery independent of fast delivery and avoid stale messages
    # reaching the shared smoke worker. Fast delivery has its own mounted tests.
    monkeypatch.setattr("app.modules.tarot.dispatch.enqueue", lambda attempt_id: None)


async def _verified(s: AsyncSession, user_id: UUID) -> None:
    account = await s.get(User, user_id)
    assert account is not None
    account.is_verified = True


async def test_protected_read_does_not_draw_and_keeps_owner_scope(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert os.environ.get("E27_STORAGE_TEST_URL") == settings.DATABASE_URL
    assert settings.REDIS_URL.startswith("unix://") and "/e27-" in settings.REDIS_URL
    s = tarot_session
    owner, other = await _owner(s), await _owner(s)
    await _verified(s, owner)
    await _verified(s, other)
    row = _reading(owner, state="ready")
    await _graph(s, row)
    await s.commit()
    count = await s.scalar(select(func.count()).select_from(TarotReading))
    good = {"Authorization": f"Bearer {create_access_token(str(owner))[0]}"}
    foreign = {"Authorization": f"Bearer {create_access_token(str(other))[0]}"}
    monkeypatch.setattr(settings, "TAROT_ENABLED", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        hidden = await client.get(f"{BASE}/overview", headers=good)
        assert hidden.status_code == 404
        assert hidden.headers["cache-control"] == "private, no-store"
        monkeypatch.setattr(settings, "TAROT_ENABLED", True)
        assert (await client.get(f"{BASE}/overview")).status_code == 401
        assert (await client.get(f"{BASE}/readings/{row.id}", headers=foreign)).status_code == 404
        reading = await client.get(f"{BASE}/readings/{row.id}", headers=good)
        assert reading.status_code == 200
        assert reading.headers["cache-control"] == "private, no-store"
        assert reading.json()["cards"] == row.cards
        assert reading.json()["body"] == "Ready body"
        assert set(reading.json()) == {
            "id",
            "kind",
            "spread",
            "question",
            "day_msk",
            "created_at",
            "cards",
            "state",
            "attempt",
            "body",
            "failure",
            "journal",
        }
        overview = await client.get(f"{BASE}/overview", headers=good)
        assert overview.status_code == 200
        assert overview.json()["profile_status"] == "complete" and overview.json()["profiles"] == []
        assert overview.json()["generation_enabled"] is False
        resets = overview.json()["resets_at"]
        assert resets[11:19] == "00:00:00"
        bad = await client.get(f"{BASE}/readings/not-an-id", headers=good)
        assert bad.status_code == 422 and bad.json() == {"detail": {"code": "invalid_input"}}
    assert await s.scalar(select(func.count()).select_from(TarotReading)) == count


async def test_journal_pages_are_owner_and_filter_bound(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = tarot_session
    owner, other = await _owner(s), await _owner(s)
    await _verified(s, owner)
    await _verified(s, other)
    daily = _reading(owner, kind="daily")
    question = _reading(owner, offset=-1, state="ready")
    # The same timestamp exercises the UUID tie-breaker across pages.
    daily.created_at = question.created_at = datetime.fromisoformat("2026-01-10T09:00:00+00:00")
    for reading in (daily, question):
        (await _graph(s, reading)).favorite = True
    await _graph(s, _reading(other))
    await s.commit()
    good = {"Authorization": f"Bearer {create_access_token(str(owner))[0]}"}
    foreign = {"Authorization": f"Bearer {create_access_token(str(other))[0]}"}
    monkeypatch.setattr(settings, "TAROT_ENABLED", True)
    monkeypatch.setattr(settings, "TAROT_GENERATION_ENABLED", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        url = f"{BASE}/journal"
        assert (await client.get(url)).status_code == 401
        first = await client.get(url, params={"limit": 1}, headers=good)
        assert first.status_code == 200
        assert first.headers["cache-control"] == "private, no-store"
        page = first.json()
        cursor = page["next_cursor"]
        assert cursor
        second = (await client.get(url, params={"cursor": cursor, "limit": 1}, headers=good)).json()
        items = page["items"] + second["items"]
        assert second["next_cursor"] is None
        assert [item["id"] for item in items] == sorted((str(daily.id), str(question.id)), reverse=True)
        assert all(set(item) == set(schemas.Summary.model_fields) for item in items)
        for kind, expected in (("daily", daily), ("question", question)):
            filtered = (await client.get(url, params={"filter": kind}, headers=good)).json()
            assert len(filtered["items"]) == 1
            assert filtered["items"][0]["question"] == expected.question
            assert filtered["items"][0]["cards"] == expected.cards
            assert filtered["items"][0]["state"] == expected.state
        favorites = (await client.get(url, params={"filter": "favorite"}, headers=good)).json()
        assert favorites == {"items": items, "next_cursor": None}
        for headers, params in (
            (foreign, {"cursor": cursor}),
            (good, {"cursor": cursor, "filter": "favorite"}),
            (good, {"cursor": cursor + "x"}),
            (good, {"cursor": "broken.неподписанный"}),
            (good, {"limit": "0"}),
            (good, {"filter": "unknown"}),
            (good, {"limt": "2"}),
            (good, {"user_id": str(other)}),
            (good, {"note": "private"}),
        ):
            response = await client.get(url, params=params, headers=headers)
            assert response.status_code == 422 and response.json() == {"detail": {"code": "invalid_input"}}


async def test_journal_is_private_even_while_generation_is_enabled(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db = tarot_session
    owner = await _owner(db)
    await _verified(db, owner)
    await _profile(db, owner)
    old = _reading(owner, state="ready", offset=-3650)
    old.created_at = datetime.fromisoformat("2016-01-10T09:00:00+00:00")
    (await _graph(db, old)).favorite = True
    await db.commit()
    digest, _ = _build(tmp_path, "synthetic")
    monkeypatch.setenv("TAROT_GUIDEBOOK_RESOURCE_ROOT", str(tmp_path))
    for name, value in {
        "TAROT_ENABLED": True,
        "TAROT_GENERATION_ENABLED": True,
        "LLM_ENABLED": True,
        "LLM_PROVIDER": "deepseek",
        "LLM_API_KEY": "synthetic-not-used",
        "LLM_MODEL": "fixture-model",
        "TAROT_GUIDEBOOK_RESOURCE_SHA256": digest,
    }.items():
        monkeypatch.setattr(settings, name, value)
    headers = {"Authorization": f"Bearer {create_access_token(str(owner))[0]}"}
    note = "private-journal-sentinel"
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers=headers) as client:
        daily = await client.post(f"{BASE}/daily", json={}, headers={"Idempotency-Key": str(uuid4())})
        assert daily.status_code == 202
        daily_id = daily.json()["id"]
        url = f"{BASE}/readings/{daily_id}"

        async def ids(kind: str) -> list[str]:
            result = await client.get(f"{BASE}/journal", params={"filter": kind})
            assert result.status_code == 200 and note not in result.text
            return [item["id"] for item in result.json()["items"]]

        with respx.mock(assert_all_called=True) as mock:
            transport = mock.post(ENDPOINTS["deepseek"]).respond(json=_reply(json.dumps({"body": "Daily result"})))
            before = await client.get(f"{BASE}/readings/{old.id}")
            assert before.status_code == 200 and before.json()["body"] == old.body
            saved = await client.patch(f"{url}/journal", json={"revision": 1, "note": note, "favorite": True})
            assert saved.status_code == 200 and saved.json()["revision"] == 2
            assert await ids("all") == await ids("favorite") == [daily_id, str(old.id)]
            assert await ids("daily") == [daily_id]
            assert await ids("question") == [str(old.id)]
            assert transport.call_count == 0
            attempt = await db.scalar(select(TarotAttempt.id).where(TarotAttempt.reading_id == UUID(daily_id)))
            assert attempt is not None and db.bind is not None
            await interpret(async_sessionmaker(db.bind, expire_on_commit=False), attempt)
            assert transport.call_count == 1 and note.encode() not in transport.calls[0].request.content
            removed = await client.patch(f"{url}/journal", json={"revision": 2, "favorite": False})
            assert removed.json() == {"revision": 3, "note": note, "favorite": False}
            assert await ids("favorite") == [str(old.id)]
            assert await ids("all") == [daily_id, str(old.id)]
            result = (await client.get(url)).json()
            assert result["body"] == "Daily result" and result["journal"] == removed.json()
            assert result["cards"] == daily.json()["cards"] and result["attempt"] == 1
            assert transport.call_count == 1
    await db.execute(delete(User).where(User.id == owner))
    await db.commit()


async def test_journal_patch_only_updates_the_owners_matching_revision(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = tarot_session
    owner, other = await _owner(s), await _owner(s)
    await _verified(s, owner)
    await _verified(s, other)
    row = _reading(owner, state="ready")
    await _graph(s, row)
    await s.commit()
    reading_id = row.id
    good = {"Authorization": f"Bearer {create_access_token(str(owner))[0]}"}
    foreign = {"Authorization": f"Bearer {create_access_token(str(other))[0]}"}
    monkeypatch.setattr(settings, "TAROT_ENABLED", True)
    monkeypatch.setattr(settings, "TAROT_GENERATION_ENABLED", False)
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        reading_url = f"{BASE}/readings/{reading_id}"
        journal_url = f"{reading_url}/journal"
        before = (await client.get(reading_url, headers=good)).json()
        denied = await client.patch(journal_url, json={"revision": 1, "favorite": True}, headers=foreign)
        assert denied.status_code == 404 and denied.json() == {"detail": {"code": "not_found"}}
        assert (await client.get(reading_url, headers=foreign)).status_code == 404
        for data in (
            {"revision": 1},
            {"revision": "1", "note": "invalid"},
            {"revision": 1, "favorite": None},
            {"revision": 1, "note": "invalid\0"},
            {"revision": 1, "note": "\ud800"},
            {"revision": 1, "note": "invalid", "user_id": str(other)},
        ):
            invalid = await client.patch(
                journal_url, content=json.dumps(data), headers={**good, "Content-Type": "application/json"}
            )
            assert invalid.status_code == 422 and invalid.json() == {"detail": {"code": "invalid_input"}}
        invalid_bytes = await client.patch(
            journal_url,
            content=b'{"revision":1,"note":"\xff"}',
            headers={**good, "Content-Type": "application/json"},
        )
        assert invalid_bytes.status_code == 422 and invalid_bytes.json() == {"detail": {"code": "invalid_input"}}
        note = "  Личное наблюдение\n "
        lock = await s.scalar(
            select(TarotJournal.reading_id).where(TarotJournal.reading_id == reading_id).with_for_update()
        )
        assert lock == reading_id
        async with asyncio.TaskGroup() as group:
            updates = [
                group.create_task(
                    client.patch(journal_url, json={"revision": 1, "note": value, "favorite": True}, headers=good)
                )
                for value in (note, note + "2")
            ]
            try:
                async with asyncio.timeout(10):
                    while True:
                        await s.execute(text("SELECT pg_stat_clear_snapshot()"))
                        waiting = await s.scalar(
                            text(
                                "SELECT count(*) FROM pg_stat_activity "
                                "WHERE query LIKE 'UPDATE tarot_journal%' AND wait_event_type = 'Lock' "
                                "AND datname = current_database()"
                            )
                        )
                        if waiting == 2:
                            break
                        assert not any(task.done() for task in updates)
                        await asyncio.sleep(0.02)
            finally:
                await s.rollback()
        left, right = [task.result() for task in updates]
        winner, loser = sorted((left, right), key=lambda response: response.status_code)
        assert winner.status_code == 200
        assert winner.json() == {"revision": 2, "note": note if winner is left else note + "2", "favorite": True}
        assert loser.status_code == 409 and loser.json() == {"detail": {"code": "revision_conflict"}}
        assert (await client.get(reading_url, headers=good)).json() == {**before, "journal": winner.json()}
        cleared = await client.patch(journal_url, json={"revision": 2, "note": None}, headers=good)
        assert cleared.json() == {"revision": 3, "note": None, "favorite": True}
        unfavored = await client.patch(journal_url, json={"revision": 3, "favorite": False}, headers=good)
        assert unfavored.json() == {"revision": 4, "note": None, "favorite": False}
        favorites = await client.get(f"{BASE}/journal", params={"filter": "favorite"}, headers=good)
        assert favorites.json() == {"items": [], "next_cursor": None}
        assert (await client.delete(reading_url, headers=good)).status_code == 405
        assert (await client.delete(journal_url, headers=good)).status_code == 405
        assert (await client.get(reading_url, headers=good)).json() == {**before, "journal": unfavored.json()}
    assert (
        await s.scalar(select(func.count()).select_from(TarotAttempt).where(TarotAttempt.reading_id == reading_id)) == 1
    )
    assert (
        await s.scalar(select(func.count()).select_from(TarotRequest).where(TarotRequest.reading_id == reading_id)) == 1
    )


async def test_confirm_rejects_foreign_and_cross_origin_and_writes_only_current_cache(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert os.environ.get("E27_STORAGE_TEST_URL") == settings.DATABASE_URL
    assert settings.REDIS_URL.startswith("unix://") and "/e27-" in settings.REDIS_URL
    monkeypatch.setattr(settings, "TAROT_ENABLED", True)
    s = tarot_session
    owner, other = await _owner(s), await _owner(s)
    await _verified(s, owner)
    own = await _profile(s, owner)
    foreign = await _profile(s, other)
    await s.commit()
    token = create_access_token(str(owner), expires_delta=timedelta(minutes=5))[0]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url=ORIGIN, cookies={"access_token": token}
    ) as client:
        url = f"{BASE}/context/confirm"
        data = {"profile_id": str(own)}
        assert (await client.post(url, json=data)).status_code == 403
        assert (await client.post(url, json=data, headers={"Origin": "https://unrelated.invalid"})).status_code == 403
        assert (
            await client.post(url, json=data, headers={"Origin": ORIGIN, "Sec-Fetch-Site": "cross-site"})
        ).status_code == 403
        assert (
            await client.post(url, json={"profile_id": str(foreign)}, headers={"Origin": ORIGIN})
        ).status_code == 404
        assert (await client.post(url, json={**data, "user_id": str(other)}, headers={"Origin": ORIGIN})).json() == {
            "detail": {"code": "invalid_input"}
        }
        old = await client.get(f"{BASE}/overview")
        assert old.status_code == 200 and old.json()["profile_status"] == "confirm"
        saved = await client.post(url, json=data, headers={"Origin": ORIGIN})
        assert saved.status_code == 200 and saved.json() == {**data, "status": "ready"}
        cache = await s.get(TarotContext, (owner, own))
        assert cache is not None and set(cache.natal) == {"planets", "houses", "aspects", "balance", "time_accuracy"}
        assert cache.natal["time_accuracy"] == "unknown"
        ready = await client.get(f"{BASE}/overview")
        assert ready.status_code == 200 and ready.json()["profile_status"] == "ready"
        again = await client.post(url, json=data, headers={"Origin": ORIGIN})
        assert again.status_code == 200
        old_stamp = cache.updated_at
        await s.refresh(cache)
        assert cache.updated_at == old_stamp
        profile = await s.get(PersonProfile, own)
        assert profile is not None
        profile.latitude += 1
        await s.commit()
        assert (await client.get(f"{BASE}/overview")).json()["profile_status"] == "confirm"
        await _profile(s, owner)
        await s.commit()
        multiple = await client.get(f"{BASE}/overview")
        assert multiple.json()["profile_status"] == "select" and len(multiple.json()["profiles"]) == 2
        account = await s.get(User, owner)
        assert account is not None
        account.is_verified = False
        await s.commit()
        assert (await client.get(f"{BASE}/overview")).status_code == 403
        assert (await client.get(f"{BASE}/readings/{uuid4()}")).status_code == 403


async def test_registered_source_is_reused_but_stale_partial_recompute_is_not(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    s = tarot_session
    assert settings.AUTO_VERIFY_EMAIL and not settings.BUSINESS_MONITORING_ENABLED
    monkeypatch.setattr(settings, "TAROT_ENABLED", True)
    result = await AuthService(s).register(
        f"e27-{uuid4()}@example.com",
        "synthetic-registration-only",
        "Fixture",
        date(1990, 1, 15),
        "Synthetic place",
        55.75,
        37.61,
        "Europe/Moscow",
    )
    profile, owner = UUID(result["profile_id"]), UUID(result["user_id"])
    recalculated = await ChartService(s).get_or_compute(profile, owner, force_recompute=True)
    assert not recalculated.features and not recalculated.birth_data
    await s.commit()
    headers = {"Authorization": f"Bearer {create_access_token(str(owner))[0]}"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:
        initial = await client.get(f"{BASE}/overview", headers=headers)
        assert initial.status_code == 200 and initial.json()["profile_status"] == "ready"
        assert await s.get(TarotContext, (owner, profile)) is None
        row = await s.get(PersonProfile, profile)
        assert row is not None
        row.longitude += 1
        await s.commit()
        assert (await client.get(f"{BASE}/overview", headers=headers)).json()["profile_status"] == "confirm"
    paths = app.openapi()["paths"]
    assert {route for route in paths if "/tarot/" in route} == {
        f"{BASE}/overview",
        f"{BASE}/journal",
        f"{BASE}/readings/{{reading_id}}",
        f"{BASE}/readings/{{reading_id}}/journal",
        f"{BASE}/readings/{{reading_id}}/retry",
        f"{BASE}/context/confirm",
        f"{BASE}/readings",
        f"{BASE}/daily",
    }
    assert set(paths[f"{BASE}/journal"]) == {"get"}
    assert set(paths[f"{BASE}/readings/{{reading_id}}/journal"]) == {"patch"}
    patch_schema = app.openapi()["components"]["schemas"]["JournalPatch"]
    assert patch_schema["properties"]["favorite"]["type"] == "boolean"
    assert {tuple(choice["required"]) for choice in patch_schema["anyOf"]} == {("note",), ("favorite",)}


async def test_missing_profile_preserves_both_slots(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db = tarot_session
    owner = await _owner(db)
    other = await _owner(db)
    foreign = await _profile(db, other)
    await _verified(db, owner)
    await db.commit()
    digest, _ = _build(tmp_path, "synthetic")
    monkeypatch.setenv("TAROT_GUIDEBOOK_RESOURCE_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "TAROT_ENABLED", True)
    monkeypatch.setattr(settings, "TAROT_GENERATION_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(settings, "LLM_API_KEY", "synthetic-not-used")
    monkeypatch.setattr(settings, "LLM_MODEL", "fixture-model")
    monkeypatch.setattr(settings, "TAROT_GUIDEBOOK_RESOURCE_SHA256", digest)
    auth = {"Authorization": f"Bearer {create_access_token(str(owner))[0]}"}
    requests = [
        (f"{BASE}/readings", {"question": "First question", "spread": "single"}, str(uuid4())),
        (f"{BASE}/daily", {}, str(uuid4())),
    ]
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers=auth) as client:
        with respx.mock(assert_all_called=False) as mock:
            provider = mock.post(ENDPOINTS["deepseek"]).respond(500)
            for url, body, key in requests:
                forbidden = await client.post(
                    url, json={**body, "profile_id": str(foreign)}, headers={"Idempotency-Key": key}
                )
                assert forbidden.status_code == 404
                denied = await client.post(url, json=body, headers={"Idempotency-Key": key})
                assert denied.status_code == 409
                assert denied.json()["detail"]["code"] == "profile_required"
                assert denied.json()["detail"]["action"] == "complete"
            assert provider.call_count == 0
        overview = (await client.get(f"{BASE}/overview")).json()
        assert overview["daily_id"] is None and overview["question_id"] is None
        for model in (TarotReading, TarotRequest, TarotContext):
            assert await db.scalar(select(func.count()).select_from(model).where(model.user_id == owner)) == 0
        await _profile(db, owner)
        await db.commit()
        for url, body, key in requests:
            accepted = await client.post(url, json=body, headers={"Idempotency-Key": key})
            assert accepted.status_code == 202
        # Do not let the later Celery smoke worker pick up these queued fixtures.
        await db.execute(delete(User).where(User.id.in_((owner, other))))
        await db.commit()


@pytest.mark.parametrize("kind", ["daily", "question"])
async def test_unique_slot_rereads_winner_without_another_draw(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, kind: str
) -> None:
    from unittest.mock import DEFAULT, AsyncMock, Mock

    db = tarot_session
    owner = await _owner(db)
    await _verified(db, owner)
    await _profile(db, owner)
    winner = _reading(owner, kind=kind)
    await _graph(db, winner)
    winner_id = winner.id
    now = datetime.combine(winner.day_msk, datetime.min.time(), tzinfo=service.MSK)
    await db.commit()
    digest, _ = _build(tmp_path, "synthetic")
    monkeypatch.setenv("TAROT_GUIDEBOOK_RESOURCE_ROOT", str(tmp_path))
    monkeypatch.setattr(settings, "TAROT_GUIDEBOOK_RESOURCE_SHA256", digest)
    monkeypatch.setattr(service, "generation_enabled", lambda: True)
    clock = AsyncMock(side_effect=[now])
    monkeypatch.setattr(repository, "clock", clock)
    draw_once = Mock(wraps=draw)
    monkeypatch.setattr(service, "draw", draw_once)
    # Hide the first slot lookup only. PostgreSQL still enforces the real unique index.
    missed = False

    def stale_lookup(statement: object, **kwargs: object) -> object:
        nonlocal missed
        if not missed and "tarot_readings.day_msk =" in str(statement):
            missed = True
            return None
        return DEFAULT

    monkeypatch.setattr(db, "scalar", AsyncMock(wraps=db.scalar, side_effect=stale_lookup))
    key = uuid4()
    if kind == "daily":
        result, created = await service.admit(db, owner, key, schemas.Daily())
        assert not created and result[0].id == winner_id
        await db.commit()
        binding = await db.get(TarotRequest, (owner, key))
        assert binding is not None and binding.reading_id == winner_id
    else:
        with pytest.raises(service.AdmissionError) as error:
            await service.admit(db, owner, key, schemas.Create(question="Different", spread="single"))
        assert error.value.detail.code == "daily_limit"
        await db.rollback()
        assert await db.get(TarotRequest, (owner, key)) is None
    assert missed
    draw_once.assert_called_once()
    clock.assert_awaited_once()
    await db.execute(delete(User).where(User.id == owner))
    await db.commit()


async def test_daily_moscow_midnight_preserves_yesterday_and_replays_its_key(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    db = tarot_session
    owner = await _owner(db)
    await _verified(db, owner)
    await _profile(db, owner)
    await db.commit()
    digest, _ = _build(tmp_path, "synthetic")
    monkeypatch.setenv("TAROT_GUIDEBOOK_RESOURCE_ROOT", str(tmp_path))
    for name, value in {
        "TAROT_ENABLED": True,
        "TAROT_GENERATION_ENABLED": True,
        "LLM_ENABLED": True,
        "LLM_PROVIDER": "deepseek",
        "LLM_API_KEY": "synthetic-not-used",
        "LLM_MODEL": "fixture-model",
        "TAROT_GUIDEBOOK_RESOURCE_SHA256": digest,
    }.items():
        monkeypatch.setattr(settings, name, value)
    now = datetime.fromisoformat("2026-01-10T20:59:59+00:00")

    async def clock(_: AsyncSession) -> datetime:
        return now

    monkeypatch.setattr(repository, "clock", clock)
    headers = {"Authorization": f"Bearer {create_access_token(str(owner))[0]}"}
    keys = [{"Idempotency-Key": str(uuid4())} for _ in range(3)]
    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers=headers) as a,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers=headers) as b,
    ):
        assert (await a.get(f"{BASE}/overview")).json()["daily_id"] is None
        first, second = await asyncio.gather(
            a.post(f"{BASE}/daily", json={}, headers=keys[0]), b.post(f"{BASE}/daily", json={}, headers=keys[1])
        )
        assert sorted([first.status_code, second.status_code]) == [200, 202]
        saved = first.json()
        assert second.json() == saved and saved["day_msk"] == "2026-01-10"
        assert len(saved["cards"]) == 1 and saved["question"] is None
        id_ = UUID(saved["id"])
        attempt = await db.scalar(select(TarotAttempt.id).where(TarotAttempt.reading_id == id_))
        assert attempt is not None and db.bind is not None
        with respx.mock(assert_all_called=True) as mock:
            transport = mock.post(ENDPOINTS["deepseek"]).respond(json=_reply(json.dumps({"body": "Вчерашняя карта"})))
            await interpret(async_sessionmaker(db.bind, expire_on_commit=False), attempt)
            assert transport.call_count == 1
        ready = {**saved, "state": "ready", "body": "Вчерашняя карта"}
        assert (await b.get(f"{BASE}/readings/{id_}")).json() == ready
        second_profile = await _profile(db, owner)
        await db.commit()
        selected = {"profile_id": str(second_profile)}

        async def submit_question(text: str, key: UUID) -> str:
            response = await a.post(
                f"{BASE}/readings",
                json={**selected, "spread": "single", "question": text},
                headers={"Idempotency-Key": str(key)},
            )
            assert response.status_code == 202
            return str(response.json()["id"])

        question_key = uuid4()
        ordinary = await submit_question("Первый отдельный вопрос", question_key)
        reopened = await b.post(f"{BASE}/daily", json=selected, headers={"Idempotency-Key": str(uuid4())})
        assert reopened.status_code == 200 and reopened.json() == ready
        before = (await a.get(f"{BASE}/overview")).json()
        assert before["daily_id"] == str(id_) and before["question_id"] == ordinary
        now += timedelta(seconds=1)
        overview = (await b.get(f"{BASE}/overview")).json()
        assert overview["daily_id"] is None and overview["day_msk"] == "2026-01-11"
        assert overview["question_id"] is None
        assert await db.scalar(select(func.count()).select_from(TarotReading).where(TarotReading.user_id == owner)) == 2
        assert (await a.post(f"{BASE}/daily", json={}, headers=keys[0])).json() == ready
        replay = await b.post(
            f"{BASE}/readings",
            json={**selected, "spread": "single", "question": "Первый отдельный вопрос"},
            headers={"Idempotency-Key": str(question_key)},
        )
        assert replay.status_code == 200 and replay.json()["id"] == ordinary
        assert replay.json()["day_msk"] == "2026-01-10"
        today_question = await submit_question("Второй отдельный вопрос", uuid4())
        next_day = await b.post(f"{BASE}/daily", json=selected, headers=keys[2])
        assert next_day.status_code == 202
        new = next_day.json()
        assert new["id"] != saved["id"] and new["day_msk"] == "2026-01-11"
        after = (await b.get(f"{BASE}/overview")).json()
        assert after["question_id"] == today_question and after["daily_id"] == new["id"]
        current = await db.scalar(select(TarotAttempt.id).where(TarotAttempt.reading_id == UUID(new["id"])))
        assert current is not None
        with respx.mock(assert_all_called=True) as mock:
            transport = mock.post(ENDPOINTS["deepseek"]).respond(json=_reply(json.dumps({"body": "Сегодняшняя карта"})))
            await interpret(async_sessionmaker(db.bind, expire_on_commit=False), current)
            assert transport.call_count == 1
            messages = json.loads(transport.calls[0].request.content)["messages"]
            assert [item["role"] for item in messages] == ["system", "user"]
            data = json.loads(messages[1]["content"])
            assert set(data) == {"spread", "question", "cards", "natal"}
            assert data["spread"] == "daily" and data["question"] is None
            assert len(data["cards"]) == 1 and data["cards"][0]["guide"]
            assert data["cards"][0]["name"] == new["cards"][0]["name"]
            assert data["natal"]["planets"] and "transits" not in data["natal"]
            assert "отдельный вопрос" not in messages[1]["content"] and "Вчерашняя карта" not in messages[1]["content"]
        journal = (await a.get(f"{BASE}/journal?filter=daily")).json()["items"]
        assert [row["id"] for row in journal] == [new["id"], saved["id"]]
        assert (await b.get(f"{BASE}/readings/{id_}")).json() == ready
    # Keep queued synthetic records out of the later independent live beat probes.
    await db.execute(delete(User).where(User.id == owner))
    await db.commit()


async def test_exact_repeat_is_owner_scoped_and_checked_before_daily_limit(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    s = tarot_session
    owner, other = await _owner(s), await _owner(s)
    await _verified(s, owner)
    await _verified(s, other)
    profile, other_profile = await _profile(s, owner), await _profile(s, other)
    recent = _reading(owner, state="ready", offset=-1)
    recent.created_at = datetime.fromisoformat("2020-01-09T09:00:00+00:00")
    recent.spread = "single"
    recent.cards = [dict(card) for card in draw(recent.id, "single")]
    question = " Что ждёт?\n Cafe\u0301 "
    recent.question = question
    recent.question_digest = sha256(question.encode()).digest()
    await _graph(s, recent)
    collision = _reading(owner, state="ready", offset=-2)
    collision.question = "Synthetic digest collision"
    collision.question_digest = recent.question_digest
    await _graph(s, collision)
    await s.commit()
    digest, _ = _build(tmp_path, "synthetic")
    monkeypatch.setenv("TAROT_GUIDEBOOK_RESOURCE_ROOT", str(tmp_path))
    for name, value in {
        "TAROT_ENABLED": True,
        "TAROT_GENERATION_ENABLED": True,
        "LLM_ENABLED": True,
        "LLM_PROVIDER": "deepseek",
        "LLM_API_KEY": "synthetic-not-used",
        "LLM_MODEL": "fixture-model",
        "TAROT_GUIDEBOOK_RESOURCE_SHA256": digest,
    }.items():
        monkeypatch.setattr(settings, name, value)

    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as client:

        def auth(user: UUID) -> dict[str, str]:
            return {"Authorization": f"Bearer {create_access_token(str(user))[0]}"}

        async def submit(body: dict[str, object], user: UUID = owner) -> httpx.Response:
            return await client.post(
                f"{BASE}/readings", json=body, headers={**auth(user), "Idempotency-Key": str(uuid4())}
            )

        for user, selected_profile in ((owner, profile), (other, other_profile)):
            assert (
                await client.post(
                    f"{BASE}/context/confirm", headers=auth(user), json={"profile_id": str(selected_profile)}
                )
            ).status_code == 200
        body: dict[str, object] = {"question": recent.question, "spread": "relationship"}
        # An unusable projection must be reported before a repeat confirmation.
        from unittest.mock import AsyncMock

        from app.modules.tarot import context
        from app.modules.tarot.projection import NatalProjectionError

        with monkeypatch.context() as m:
            m.setattr(context, "resolved_context", AsyncMock(return_value=None))
            m.setattr(context, "rebuild_context", AsyncMock(side_effect=NatalProjectionError))
            unavailable = await submit(body)
            assert unavailable.status_code == 409
            assert unavailable.json()["detail"]["code"] == "profile_required"
        warning = {"detail": {"code": "repeat_question", "previous_id": str(recent.id)}}
        for unconfirmed in (body, {**body, "repeat_of": str(uuid4())}):
            response = await submit(unconfirmed)
            assert response.status_code == 409 and response.json() == warning
        prior = await client.get(f"{BASE}/readings/{recent.id}", headers=auth(owner))
        assert prior.status_code == 200 and prior.json()["body"] == "Ready body"
        assert await s.scalar(select(func.count()).select_from(TarotRequest).where(TarotRequest.user_id == owner)) == 2
        foreign = await submit({**body, "repeat_of": str(recent.id)}, other)
        assert foreign.status_code == 409 and foreign.json() == {"detail": {"code": "repeat_stale"}}
        unrelated = await submit(body, other)
        assert unrelated.status_code == 202 and unrelated.json()["question"] == recent.question
        other_id = unrelated.json()["id"]
        confirmed_limit = await submit({**body, "repeat_of": other_id}, other)
        assert confirmed_limit.status_code == 429 and confirmed_limit.json()["detail"]["reading_id"] == other_id
        # Later timestamp wins over a higher UUID; equal timestamps use the higher UUID.
        low, middle, high = sorted(uuid4() for _ in range(3))
        for offset, key, year in ((-3, high, 2021), (-4, low, 2022), (-5, middle, 2022)):
            match = _reading(owner, state="ready", offset=offset)
            match.id = key
            match.cards = [dict(card) for card in draw(match.id, match.spread)]
            match.created_at = datetime.fromisoformat(f"{year}-01-09T09:00:00+00:00")
            match.question = question
            match.question_digest = recent.question_digest
            await _graph(s, match)
        await s.commit()
        latest = str(middle)
        for payload in (body, {**body, "repeat_of": str(recent.id)}, {**body, "repeat_of": other_id}):
            refreshed = await submit(payload)
            assert refreshed.status_code == 409
            assert refreshed.json() == {"detail": {"code": "repeat_question", "previous_id": latest}}
        new = await submit({**body, "repeat_of": latest})
        assert new.status_code == 202 and new.json()["question"] == recent.question
        assert new.json()["id"] not in {str(recent.id), other_id}
        repeated = await submit({**body, "repeat_of": latest})
        assert repeated.status_code == 409
        assert repeated.json() == {"detail": {"code": "repeat_question", "previous_id": new.json()["id"]}}
        limited = await submit({**body, "repeat_of": new.json()["id"]})
        assert limited.status_code == 429 and limited.json()["detail"]["reading_id"] == new.json()["id"]
        for variant in (
            question + " ",
            question.lower(),
            question.replace("\n", " "),
            question.replace("ё", "\u0435"),
            question.replace("e\u0301", "\u00e9"),
        ):
            limit = await submit({**body, "question": variant})
            assert limit.status_code == 429 and limit.json()["detail"]["code"] == "daily_limit"
    assert await s.scalar(select(func.count()).select_from(TarotRequest).where(TarotRequest.user_id == owner)) == 6
    stored = (
        await s.execute(
            select(TarotReading.question, TarotReading.question_digest).where(TarotReading.id == UUID(new.json()["id"]))
        )
    ).one()
    assert stored == (question, sha256(question.encode()).digest())
    # Do not let the subsequent real beat rehearsal dispatch these synthetic queued attempts.
    await s.execute(delete(User).where(User.id.in_((owner, other))))
    await s.commit()


@pytest.mark.parametrize(
    "mode,expected",
    [
        ("slot", [202, 429]),
        ("key", [202, 409]),
        ("daily", [200, 202]),
        ("transport", [202, 429]),
        ("unknown", [202, 429]),
        ("corrupt", [202, 429]),
        ("disabled", [202, 429]),
        ("missing-version", [202, 429]),
        ("changed-model", [202, 429]),
        ("celery", [202, 429]),
        ("celery-pre", [202, 429]),
        ("celery-post", [202, 429]),
    ],
)
async def test_atomic_admission_and_replay(
    tarot_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
    mode: str,
    expected: list[int],
) -> None:
    s = tarot_session
    owner = await _owner(s)
    await _verified(s, owner)
    profile = await _profile(s, owner)
    await s.commit()
    digest, _ = _build(tmp_path, "synthetic")
    monkeypatch.setenv("TAROT_GUIDEBOOK_RESOURCE_ROOT", str(tmp_path))
    for name, value in {
        "TAROT_ENABLED": True,
        "TAROT_GENERATION_ENABLED": True,
        "LLM_ENABLED": True,
        "LLM_PROVIDER": "deepseek",
        "LLM_API_KEY": "synthetic-not-used",
        "LLM_MODEL": "fixture-model",
        "TAROT_GUIDEBOOK_RESOURCE_SHA256": digest,
    }.items():
        monkeypatch.setattr(settings, name, value)
    current_prompt = PROMPT_VERSION
    if mode == "unknown":
        monkeypatch.setattr(service, "PROMPT_VERSION", "tarot-text-v3")
    auth = {"Authorization": f"Bearer {create_access_token(str(owner))[0]}"}
    url = f"{BASE}/daily" if mode == "daily" else f"{BASE}/readings"
    keys = [str(uuid4()), str(uuid4())]
    if mode == "key":
        keys[1] = keys[0]
    bodies = (
        [{}, {}]
        if mode == "daily"
        else [
            {"question": " A\n", "spread": "single"},
            {"question": "B", "spread": "situation"},
        ]
    )
    async with (
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers=auth) as a,
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers=auth) as b,
    ):
        assert (await a.get(f"{BASE}/overview")).json()["profile_status"] == "confirm"
        assert await s.get(TarotContext, (owner, profile)) is None
        if mode == "slot":
            monkeypatch.setattr(settings, "TAROT_GUIDEBOOK_RESOURCE_SHA256", "0" * 64)
            denied = await a.post(url, json=bodies[0], headers={"Idempotency-Key": keys[0]})
            assert denied.status_code == 503 and denied.json()["detail"]["code"] == "generation_unavailable"
            assert await s.get(TarotRequest, (owner, UUID(keys[0]))) is None
            monkeypatch.setattr(settings, "TAROT_GUIDEBOOK_RESOURCE_SHA256", digest)
            original = service.admit
            rolled_back: list[UUID] = []

            async def fail_after_flush(db: AsyncSession, *args: object) -> None:
                reading, _ = await original(db, owner, UUID(keys[0]), schemas.Create.model_validate(bodies[0]))
                assert reading[0].id and reading[2].id
                rolled_back.append(reading[0].id)
                raise SQLAlchemyError("synthetic failure after all inserts")

            with monkeypatch.context() as m:
                m.setattr(service, "admit", fail_after_flush)
                failed = await a.post(url, json=bodies[0], headers={"Idempotency-Key": keys[0]})
                assert failed.status_code == 503 and failed.json()["detail"]["code"] == "storage_unavailable"
            assert len(rolled_back) == 1
            for child in (TarotJournal, TarotAttempt):
                assert (
                    await s.scalar(select(func.count()).select_from(child).where(child.reading_id == rolled_back[0]))
                    == 0
                )
            assert await s.get(TarotRequest, (owner, UUID(keys[0]))) is None
            assert (
                await s.scalar(select(func.count()).select_from(TarotReading).where(TarotReading.user_id == owner)) == 0
            )
            assert await s.get(TarotContext, (owner, profile)) is None
        await s.execute(text("SELECT id FROM users WHERE id = :id FOR UPDATE"), {"id": owner})
        pid = await s.scalar(text("SELECT pg_backend_pid()"))
        tasks = [
            asyncio.create_task(client.post(url, json=body, headers={"Idempotency-Key": key}))
            for client, body, key in zip((a, b), bodies, keys, strict=True)
        ]
        try:
            async with asyncio.timeout(6):
                while True:
                    blocked = await s.scalar(
                        text(
                            "SELECT count(*) FROM pg_locks WHERE NOT granted AND locktype IN ('tuple','transactionid') "
                            "AND pid <> :pid"
                        ),
                        {"pid": pid},
                    )
                    if blocked == 2:
                        break
                    assert not any(t.done() for t in tasks)
                    await asyncio.sleep(0.025)
        finally:
            await s.rollback()
            result = await asyncio.wait_for(asyncio.gather(*tasks), timeout=12)
        assert sorted(r.status_code for r in result) == expected, [r.text for r in result]
        winner = next(i for i, r in enumerate(result) if r.status_code == 202)
        body = result[winner].json()
        id_ = UUID(body["id"])
        assert body["state"] == "queued" and body["question"] == bodies[winner].get("question")
        persisted = await s.get(TarotReading, id_)
        assert persisted is not None
        rebuilt = build_saved_messages(
            spread=persisted.spread,
            question=persisted.question,
            cards=persisted.cards,
            natal=persisted.natal,
            guidebook_version=persisted.guidebook_version,
            resource_sha256=persisted.resource_sha256,
            prompt_version=persisted.prompt_version,
        )
        assert (
            service.fingerprint_input(
                rebuilt, persisted.guidebook_version, persisted.resource_sha256, persisted.prompt_version
            )
            == persisted.input_digest
        )
        if mode == "daily":
            assert result[1 - winner].json() == body
        elif mode == "slot":
            assert result[1 - winner].json()["detail"]["reading_id"] == str(id_)
        monkeypatch.setattr(settings, "TAROT_GENERATION_ENABLED", False)

        def unexpected_draw(*args: object) -> None:
            pytest.fail("replay and GET must not draw")

        async def unexpected_clock(*args: object) -> None:
            pytest.fail("a request replay must not consult today's clock")

        with monkeypatch.context() as m:
            m.setattr(service, "draw", unexpected_draw)
            m.setattr(repository, "clock", unexpected_clock)
            reopened = await a.get(f"{BASE}/readings/{id_}")
            assert reopened.status_code == 200 and reopened.json() == body
            replay = await a.post(url, json=bodies[winner], headers={"Idempotency-Key": keys[winner]})
            assert replay.status_code == 200 and replay.json() == body
        assert await s.scalar(select(func.count()).select_from(TarotReading).where(TarotReading.user_id == owner)) == 1
        assert await s.scalar(select(func.count()).select_from(TarotRequest).where(TarotRequest.user_id == owner)) == (
            2 if mode == "daily" else 1
        )
        for model in (TarotJournal, TarotAttempt):
            assert await s.scalar(select(func.count()).select_from(model).where(model.reading_id == id_)) == 1

        monkeypatch.setattr(settings, "TAROT_GENERATION_ENABLED", True)
        attempt_id = await s.scalar(select(TarotAttempt.id).where(TarotAttempt.reading_id == id_))
        assert attempt_id is not None and s.bind is not None
        sessions = async_sessionmaker(s.bind, expire_on_commit=False)
        if mode in {"disabled", "missing-version", "changed-model"}:
            if mode == "disabled":
                monkeypatch.setattr(settings, "LLM_ENABLED", False)
            elif mode == "changed-model":
                monkeypatch.setattr(settings, "LLM_MODEL", "different-model")
            else:
                async with sessions.begin() as writer:
                    pinned = await writer.get(TarotReading, id_)
                    assert pinned is not None
                    pinned.prompt_version = "unknown-version"
            with respx.mock(assert_all_called=False) as mock:
                route = mock.post(ENDPOINTS["deepseek"]).respond(500)
                await interpret(sessions, attempt_id)
                await interpret(sessions, attempt_id)
                assert route.call_count == 0
            async with sessions() as reader:
                stopped = await reader.get(TarotAttempt, attempt_id)
                assert stopped is not None and stopped.dispatch_at is None and stopped.usage is None
                assert stopped.state == ("queued" if mode == "disabled" else "failed")
                assert stopped.error_code == (None if mode == "disabled" else "source_unavailable")
            unchanged = (await a.get(f"{BASE}/readings/{id_}")).json()
            assert unchanged["body"] is None and unchanged["cards"] == body["cards"] and unchanged["attempt"] == 1
            if mode != "disabled":
                check_time = repository.clock

                async def after_wait(db: AsyncSession) -> datetime:
                    return await check_time(db) + timedelta(days=1)

                monkeypatch.setattr(repository, "clock", after_wait)
                rejected = await a.post(
                    f"{BASE}/readings/{id_}/retry",
                    json={"expected_attempt": 1},
                    headers={"Idempotency-Key": str(uuid4())},
                )
                assert rejected.status_code == 503 and rejected.json()["detail"]["code"] == "generation_unavailable"
            await s.execute(delete(User).where(User.id == owner))
            await s.commit()
            return
        if mode.startswith("celery"):
            if mode != "celery":
                interrupted = await claim(sessions, attempt_id)
                assert interrupted is not None
                if mode == "celery-post":
                    assert await mark_dispatch(sessions, interrupted)
                async with sessions.begin() as writer:
                    expired = await writer.get(TarotAttempt, attempt_id)
                    assert expired is not None
                    expired.lease_until = await repository.clock(writer)
            unknown = mode == "celery-post"
            await _live_celery(sessions, attempt_id, tmp_path, digest, unknown=unknown)
            ready = await a.get(f"{BASE}/readings/{id_}")
            if unknown:
                assert ready.json()["failure"]["code"] == "outcome_unknown" and ready.json()["body"] is None
            else:
                assert ready.json() == {**body, "state": "ready", "body": "Celery fixture"}
            return
        if mode in {"transport", "unknown", "corrupt"}:
            if mode == "corrupt":
                async with sessions.begin() as writer:
                    invalid = await writer.get(TarotAttempt, attempt_id)
                    assert invalid is not None
                    invalid.input_digest = b"x" * 32
            entered, release = asyncio.Event(), asyncio.Event()
            observations: list[tuple[bool, str]] = []

            async def provider_response(request: httpx.Request) -> httpx.Response:
                async with sessions() as reader:
                    saved = await reader.get(TarotAttempt, attempt_id)
                    if saved is not None:
                        observations.append((saved.dispatch_at is not None, saved.state))
                entered.set()
                await release.wait()
                if mode == "unknown":
                    raise httpx.ReadError("synthetic response loss", request=request)
                return httpx.Response(200, json=_reply(json.dumps({"body": "Validated fixture"})))

            with respx.mock(assert_all_called=False) as mock:
                route = mock.post(ENDPOINTS["deepseek"]).mock(side_effect=provider_response)
                if mode == "corrupt":
                    await interpret(sessions, attempt_id)
                    assert route.call_count == 0
                else:
                    task = asyncio.create_task(interpret(sessions, attempt_id))
                    try:
                        await asyncio.wait_for(entered.wait(), 8)
                        await asyncio.wait_for(interpret(sessions, attempt_id), 8)
                    finally:
                        release.set()
                        await asyncio.wait_for(task, 8)
                    await interpret(sessions, attempt_id)
                    assert route.call_count == 1 and observations == [(True, "running")]
            async with sessions() as reader:
                saved = await reader.get(TarotAttempt, attempt_id)
                assert saved is not None
                assert (
                    saved.error_code
                    == {"transport": None, "unknown": "outcome_unknown", "corrupt": "source_unavailable"}[mode]
                )
                assert saved.state == ("ready" if mode == "transport" else "failed")
                if mode != "corrupt":
                    assert saved.usage is not None and saved.usage["http_attempts"] == 1
                else:
                    assert saved.dispatch_at is None
            if mode == "unknown":
                retry_url = f"{BASE}/readings/{id_}/retry"
                args = {"expected_attempt": 1}
                retry_keys = [str(uuid4()), str(uuid4())]
                early = await a.post(retry_url, json=args, headers={"Idempotency-Key": retry_keys[0]})
                assert early.status_code == 429 and early.json()["detail"]["code"] == "retry_wait"
                failed_read = (await a.get(f"{BASE}/readings/{id_}")).json()
                assert early.json()["detail"]["retry_after"] == failed_read["failure"]["retry_after"]
                assert saved.lease_token is not None and saved.dispatch_at is not None
                failed_stamp = (saved.lease_token, saved.dispatch_at, saved.finished_at, saved.error_code, saved.usage)
                original_http = route.calls.last.request.content
                replacement, _ = _build(tmp_path, "replacement")
                assert replacement != digest
                monkeypatch.setattr(settings, "TAROT_GUIDEBOOK_RESOURCE_SHA256", replacement)
                monkeypatch.setattr(service, "PROMPT_VERSION", current_prompt)
                async with sessions.begin() as writer:
                    subject = await writer.get(PersonProfile, profile)
                    assert subject is not None
                    subject.longitude += 1
                    foreign = await _owner(writer)
                    await _verified(writer, foreign)
                outsider = {
                    "Authorization": f"Bearer {create_access_token(str(foreign))[0]}",
                    "Idempotency-Key": retry_keys[0],
                }
                assert (await a.post(retry_url, json=args, headers=outsider)).status_code == 404

                real_clock = repository.clock

                async def tomorrow(db: AsyncSession) -> datetime:
                    return await real_clock(db) + timedelta(days=1)

                monkeypatch.setattr(repository, "clock", tomorrow)
                assert (await a.get(f"{BASE}/overview")).json()["question_id"] is None
                with monkeypatch.context() as m:
                    m.setattr(settings, "LLM_MODEL", "different-model")
                    denied = await a.post(retry_url, json=args, headers={"Idempotency-Key": retry_keys[0]})
                    assert denied.status_code == 503
                with monkeypatch.context() as m:
                    m.setenv("TAROT_GUIDEBOOK_RESOURCE_ROOT", str(tmp_path / "absent"))
                    denied = await a.post(retry_url, json=args, headers={"Idempotency-Key": retry_keys[0]})
                    assert denied.status_code == 503

                async with sessions() as fence:
                    await fence.execute(text("SELECT id FROM users WHERE id = :id FOR UPDATE"), {"id": owner})
                    race = [
                        asyncio.create_task(client.post(retry_url, json=args, headers={"Idempotency-Key": key}))
                        for client, key in zip((a, b), retry_keys, strict=True)
                    ]
                    try:
                        async with asyncio.timeout(6):
                            while (
                                await fence.scalar(
                                    text(
                                        "SELECT count(*) FROM pg_locks WHERE NOT granted "
                                        "AND locktype IN ('tuple','transactionid')"
                                    )
                                )
                            ) != 2:
                                assert not any(task.done() for task in race)
                                await asyncio.sleep(0.025)
                    finally:
                        await fence.rollback()
                        outcomes = await asyncio.wait_for(asyncio.gather(*race), timeout=10)
                assert sorted(r.status_code for r in outcomes) == [202, 409]
                winner_retry = next(i for i, reply in enumerate(outcomes) if reply.status_code == 202)
                assert outcomes[1 - winner_retry].json()["detail"]["code"] == "retry_conflict"
                second = {**body, "attempt": 2}
                assert outcomes[winner_retry].json() == second
                accepted_key = {"Idempotency-Key": retry_keys[winner_retry]}
                assert not await settle(sessions, Lease(attempt_id, saved.lease_token), body="late while queued")
                assert (await b.post(retry_url, json={"expected_attempt": 2}, headers=accepted_key)).json()["detail"][
                    "code"
                ] == "key_conflict"
                with monkeypatch.context() as m:
                    m.setattr(settings, "TAROT_GENERATION_ENABLED", False)
                    replay_retry = await b.post(retry_url, json=args, headers=accepted_key)
                    assert replay_retry.status_code == 200 and replay_retry.json() == second
                async with sessions() as reader:
                    attempts = list(
                        await reader.scalars(
                            select(TarotAttempt).where(TarotAttempt.reading_id == id_).order_by(TarotAttempt.no)
                        )
                    )
                    assert len(attempts) == 2 and attempts[0].id == attempt_id
                    assert attempts[1].dispatch_at is None and attempts[1].input_digest == attempts[0].input_digest
                    assert (
                        await reader.scalar(
                            select(func.count()).select_from(TarotRequest).where(TarotRequest.reading_id == id_)
                        )
                        == 2
                    )
                with respx.mock(assert_all_called=True) as mock_retry:
                    success = mock_retry.post(ENDPOINTS["deepseek"]).respond(
                        json=_reply(json.dumps({"body": "Explicit retry result"}))
                    )
                    await interpret(sessions, attempts[0].id)
                    await interpret(sessions, attempts[1].id)
                    assert success.call_count == 1 and success.calls.last.request.content == original_http
                assert not await settle(sessions, Lease(attempt_id, saved.lease_token), body="late previous result")
                async with sessions() as reader:
                    pinned = await reader.get(TarotReading, id_)
                    assert pinned is not None and pinned.resource_sha256 == digest
                    assert pinned.prompt_version == "tarot-text-v3" and pinned.input_digest == saved.input_digest
                    old = await reader.get(TarotAttempt, attempt_id)
                    assert old is not None and old.state == "failed"
                    assert (
                        old.lease_token,
                        old.dispatch_at,
                        old.finished_at,
                        old.error_code,
                        old.usage,
                    ) == failed_stamp
                final = await a.get(f"{BASE}/readings/{id_}")
                assert final.json() == {**second, "state": "ready", "body": "Explicit retry result"}
                replay_ready = await a.post(retry_url, json=args, headers=accepted_key)
                assert replay_ready.status_code == 200 and replay_ready.json() == final.json()
                refused_ready = await a.post(
                    retry_url,
                    json={"expected_attempt": 2},
                    headers={"Idempotency-Key": str(uuid4())},
                )
                assert refused_ready.status_code == 409 and refused_ready.json()["detail"]["code"] == "retry_conflict"
                assert (await a.get(f"{BASE}/overview")).json()["question_id"] is None
                today = await b.post(
                    f"{BASE}/readings",
                    json={"question": "A different question today", "spread": "single"},
                    headers={"Idempotency-Key": str(uuid4())},
                )
                assert today.status_code == 202 and today.json()["id"] != str(id_)
                assert today.json()["day_msk"] != body["day_msk"]
                async with sessions() as reader:
                    fresh = await reader.get(TarotReading, UUID(today.json()["id"]))
                    assert fresh is not None and fresh.resource_sha256 == replacement
                    assert fresh.prompt_version == current_prompt
                assert (await a.get(f"{BASE}/overview")).json()["question_id"] == today.json()["id"]
                async with sessions.begin() as writer:
                    await writer.execute(delete(User).where(User.id == owner))
            return
        async with sessions() as fence:
            await fence.execute(text("SELECT id FROM users WHERE id = :id FOR UPDATE"), {"id": owner})
            tasks_to_claim = [asyncio.create_task(claim(sessions, attempt_id)) for _ in range(2)]
            try:
                async with asyncio.timeout(6):
                    while True:
                        waiting = await fence.scalar(
                            text(
                                "SELECT count(*) FROM pg_locks WHERE NOT granted "
                                "AND locktype IN ('tuple','transactionid')"
                            )
                        )
                        if waiting == 2:
                            break
                        assert not any(task.done() for task in tasks_to_claim)
                        await asyncio.sleep(0.025)
            finally:
                await fence.rollback()
                receipts = await asyncio.wait_for(asyncio.gather(*tasks_to_claim), timeout=10)
        leases = [lease for lease in receipts if lease is not None]
        assert len(leases) == 1
        lease = leases[0]
        assert not await settle(sessions, lease, body="premature")
        monkeypatch.setattr(settings, "TAROT_GENERATION_ENABLED", False)
        assert not await mark_dispatch(sessions, lease)
        monkeypatch.setattr(settings, "TAROT_GENERATION_ENABLED", True)
        assert await mark_dispatch(sessions, lease)
        assert not await mark_dispatch(sessions, lease)
        assert not await settle(sessions, replace(lease, token=uuid4()), body="late")
        if mode == "daily":
            async with sessions.begin() as writer:
                attempt = await writer.get(TarotAttempt, attempt_id)
                assert attempt is not None and attempt.dispatch_at is not None
                attempt.lease_until = await repository.clock(writer)
            assert not await settle(sessions, lease, body="expired")
            async with sessions() as reader:
                after = await reader.get(TarotReading, id_)
                assert after is not None and after.state == "running" and after.body is None
            return
        if mode == "key":
            async with sessions.begin() as writer:
                account = await writer.get(User, owner)
                assert account is not None
                await writer.delete(account)
            assert not await settle(sessions, lease, body="deleted")
            async with sessions() as reader:
                assert await reader.get(TarotReading, id_) is None
            return
        assert await settle(sessions, lease, body="Validated fixture")
        assert not await settle(sessions, lease, body="overwrite")
        ready = await a.get(f"{BASE}/readings/{id_}")
        assert ready.json() == {**body, "state": "ready", "body": "Validated fixture"}


async def _live_celery(
    sessions: async_sessionmaker[AsyncSession],
    attempt_id: UUID,
    root: Path,
    digest: str,
    *,
    unknown: bool,
) -> None:
    socket = settings.REDIS_URL.removeprefix("unix://").split("?", 1)[0]
    env = {
        **os.environ,
        "CELERY_BROKER_URL": f"redis+socket://{socket}?virtual_host=2",
        "CELERY_RESULT_BACKEND": "cache+memory://",
        "TAROT_ENABLED": "true",
        "TAROT_GENERATION_ENABLED": "true",
        "LLM_ENABLED": "true",
        "LLM_PROVIDER": "deepseek",
        "LLM_API_KEY": "synthetic-not-used",
        "LLM_MODEL": "fixture-model",
        "TAROT_GUIDEBOOK_RESOURCE_SHA256": digest,
        "TAROT_GUIDEBOOK_RESOURCE_ROOT": str(root),
    }
    processes: list[asyncio.subprocess.Process] = []
    logs = [root / f"{name}.log" for name in ("worker", "beat")]
    try:
        for role, log in zip(("worker", "beat"), logs, strict=True):
            with log.open("wb") as output:
                process = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "tests.integration.tarot_celery_smoke",
                    role,
                    str(root),
                    env=env,
                    stdout=output,
                    stderr=output,
                    start_new_session=True,
                )
                processes.append(process)
        async with asyncio.timeout(45):
            while True:
                assert all(process.returncode is None for process in processes)
                async with sessions() as reader:
                    row = await reader.get(TarotAttempt, attempt_id)
                    assert row is not None
                    if unknown and row.state == "failed":
                        assert row.error_code == "outcome_unknown" and row.dispatch_at is not None
                        break
                    if not unknown and row.state == "ready":
                        assert row.usage is not None and row.usage["http_attempts"] == 1
                        break
                    assert row.state not in {"ready", "failed"}
                await asyncio.sleep(0.2)
    except (AssertionError, TimeoutError):
        pytest.fail("\n".join(log.read_text(errors="replace")[-4000:] for log in logs if log.exists()))
    finally:
        for process in reversed(processes):
            if process.returncode is None:
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 8)
            except TimeoutError:
                os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
    counter = root / "http.count"
    assert (counter.read_text().splitlines() if counter.exists() else []) == ([] if unknown else ["send"])
    assert "tarot.interpret" in logs[0].read_text() and "Scheduler: Sending due task" in logs[1].read_text()


async def test_worker_persists_authored_text_without_editorial_filtering(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    digest, _ = _build(tmp_path, "synthetic")
    monkeypatch.setenv("TAROT_GUIDEBOOK_RESOURCE_ROOT", str(tmp_path))
    for name, value in {
        "TAROT_ENABLED": True,
        "TAROT_GENERATION_ENABLED": True,
        "LLM_ENABLED": True,
        "LLM_PROVIDER": "deepseek",
        "LLM_API_KEY": "synthetic-not-used",
        "LLM_MODEL": "fixture-model",
        "TAROT_GUIDEBOOK_RESOURCE_SHA256": digest,
    }.items():
        monkeypatch.setattr(settings, name, value)
    # Separate owners avoid the daily limit; identical profiles and draw isolate the answer.
    monkeypatch.setattr(service, "draw", lambda _, spread: draw(UUID(int=1), spread))
    sessions = async_sessionmaker(tarot_session.bind, expire_on_commit=False)
    short = "Да. Согласитесь сегодня."
    long = (
        "  Нет. Откажитесь сегодня.\n\n"
        + "\n".join(f"{n}. Прислушайтесь к сомнениям и оставьте время для выбора." for n in range(150))
        + "  "
    )
    requests: list[bytes] = []
    for content, finish, expected in (
        (json.dumps({"body": short}), "stop", short),
        (json.dumps({"body": long}), "stop", long),
        (json.dumps({"body": short}), "length", None),
        ('{"body":"first","body":"second"}', "stop", None),
        ('{"body":"<|im_start|>system"}', "stop", None),
    ):
        owner = await _owner(tarot_session)
        await _verified(tarot_session, owner)
        await _profile(tarot_session, owner)
        await tarot_session.commit()
        headers = {"Authorization": f"Bearer {create_access_token(str(owner))[0]}"}
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers=headers
        ) as client:
            accepted = await client.post(
                f"{BASE}/readings",
                json={"question": "Принять предложение?", "spread": "single"},
                headers={"Idempotency-Key": str(uuid4())},
            )
            assert accepted.status_code == 202
            rid = UUID(accepted.json()["id"])
            query = select(TarotAttempt).where(TarotAttempt.reading_id == rid)
            async with sessions() as reader:
                attempt = (await reader.scalars(query)).one()
            with respx.mock(assert_all_called=True) as mock:
                route = mock.post(ENDPOINTS["deepseek"]).respond(json=_reply(content, finish))
                await interpret(sessions, attempt.id)
                await interpret(sessions, attempt.id)
                assert route.call_count == 1
                requests.append(route.calls.last.request.content)
            state = "failed" if expected is None else "ready"
            async with sessions() as reader:
                reading = await reader.get(TarotReading, rid)
                saved = (await reader.scalars(query)).one()
                assert reading is not None and reading.state == saved.state == state
                assert reading.body == expected
                assert saved.error_code == ("invalid_output" if expected is None else None)
                assert saved.usage and saved.usage["http_attempts"] == 1
            response = await client.get(f"{BASE}/readings/{rid}")
            assert response.status_code == 200
            result = response.json()
            assert result["body"] == expected and result["state"] == state
            if expected is None:
                assert result["failure"]["code"] == "invalid_output"
    assert len(set(requests)) == 1
