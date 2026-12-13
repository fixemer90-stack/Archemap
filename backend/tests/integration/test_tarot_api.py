"""Read and confirm through the mounted Tarot API on socket-only services."""

import os
from collections.abc import AsyncIterator
from datetime import date, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.security import create_access_token
from app.infrastructure.database import engine
from app.infrastructure.redis import get_redis_client
from app.main import app
from app.modules.auth.service import AuthService
from app.modules.charts.service import ChartService
from app.modules.profiles.models import PersonProfile
from app.modules.tarot.models import TarotContext, TarotReading
from app.modules.users.models import User
from tests.integration.test_tarot_storage import _graph, _owner, _profile, _reading

pytest_plugins = ("tests.integration.test_tarot_storage",)
BASE = "/api/v1/tarot"
ORIGIN = "http://localhost:3000"


@pytest.fixture(autouse=True)
async def api_sockets(tarot_session: AsyncSession) -> AsyncIterator[None]:
    assert tarot_session.bind is not None
    assert os.environ.get("E27_STORAGE_TEST_URL") == settings.DATABASE_URL
    assert settings.REDIS_URL.startswith("unix://") and "/e27-" in settings.REDIS_URL
    yield
    await engine.dispose()
    await get_redis_client().aclose()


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
        f"{BASE}/readings/{{reading_id}}",
        f"{BASE}/context/confirm",
    }
