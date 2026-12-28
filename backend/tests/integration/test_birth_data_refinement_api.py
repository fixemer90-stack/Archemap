"""API integration coverage for birth-data refinement."""

from __future__ import annotations

import uuid
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, time
from unittest.mock import AsyncMock, MagicMock

import pytest
from httpx import AsyncClient
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.security import create_access_token
from app.modules.profiles.models import PersonProfile, ProfileBirthDataRevision
from app.modules.profiles.refinement import create_geocode_selection_token
from app.modules.users.models import User
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s14 import activate


@pytest.fixture
async def db_session(sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncSession]:
    monkeypatch.setattr(settings, "LLM_MODEL", "mock")
    cache = AsyncMock()
    cache.get.return_value = None
    monkeypatch.setattr("app.modules.profiles.router.get_redis_client", lambda: cache)
    await activate(sessions)
    async with sessions() as db:
        yield db


async def _seed_user_profile(db: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    user_id = uuid.uuid4()
    profile_id = uuid.uuid4()
    db.add(
        User(
            id=user_id,
            email=f"refinement-api-{user_id}@example.com",
            name="Refinement API",
            hashed_password="not-used",  # noqa: S106
            is_active=True,
            is_verified=True,
        )
    )
    await db.flush()
    db.add(
        PersonProfile(
            id=profile_id,
            user_id=user_id,
            name="Profile",
            birth_date=date(1990, 1, 1),
            birth_time=time(12, 0),
            birth_time_accuracy="exact",
            birth_place="Moscow, Russia",
            latitude=55.7558,
            longitude=37.6173,
            timezone="Europe/Moscow",
        )
    )
    await db.commit()
    return user_id, profile_id


def _payload(*, place: str = "Saint Petersburg, Russia") -> dict[str, object]:
    payload: dict[str, object] = {
        "birth_time": "08:35:00",
        "birth_time_accuracy": "exact",
        "birth_place": place,
        "latitude": 59.9343,
        "longitude": 30.3351,
        "timezone": "Europe/Moscow",
    }
    payload["geocode_selection_token"] = create_geocode_selection_token(
        secret=settings.SECRET_KEY,
        place=place,
        latitude=59.9343,
        longitude=30.3351,
        timezone="Europe/Moscow",
        now=datetime.now(UTC),
    )
    return payload


async def test_refinement_api_success_replay_conflict_cooldown_and_status(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id, profile_id = await _seed_user_profile(db_session)
    client.cookies.set("access_token", create_access_token(str(user_id))[0])
    monkeypatch.setattr(settings, "BIRTH_DATA_REFINEMENT_ENABLED", True)
    key = str(uuid.uuid4())

    response = await client.post(
        f"/api/v1/profiles/{profile_id}/birth-data-refinements",
        headers={"Idempotency-Key": key},
        json=_payload(),
    )
    assert response.status_code == 202
    accepted = response.json()
    assert accepted["status"] == "queued"
    assert accepted["changed_fields"] == ["birth_time", "birth_place", "latitude", "longitude"]

    replay = await client.post(
        f"/api/v1/profiles/{profile_id}/birth-data-refinements",
        headers={"Idempotency-Key": key},
        json=_payload(),
    )
    assert replay.status_code == 202
    assert replay.json()["revision_id"] == accepted["revision_id"]

    conflict = await client.post(
        f"/api/v1/profiles/{profile_id}/birth-data-refinements",
        headers={"Idempotency-Key": key},
        json=_payload(place="Different label"),
    )
    assert conflict.status_code == 409
    assert conflict.json()["code"] == "idempotency_key_conflict"

    cooldown = await client.post(
        f"/api/v1/profiles/{profile_id}/birth-data-refinements",
        headers={"Idempotency-Key": str(uuid.uuid4())},
        json={**_payload(), "birth_time": "09:00:00"},
    )
    assert cooldown.status_code == 429
    assert cooldown.json()["code"] == "birth_data_refinement_cooldown"
    assert int(cooldown.headers["Retry-After"]) > 0

    status_response = await client.get(f"/api/v1/profiles/{profile_id}/birth-data-refinement-status")
    assert status_response.status_code == 200
    assert status_response.json()["can_refine"] is False

    revision_response = await client.get(
        f"/api/v1/profiles/{profile_id}/birth-data-refinements/{accepted['revision_id']}"
    )
    assert revision_response.status_code == 200
    assert revision_response.json()["generation_id"] == accepted["generation_id"]


async def test_broker_unavailable_does_not_block_durable_receipt(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id, profile_id = await _seed_user_profile(db_session)
    client.cookies.set("access_token", create_access_token(str(user_id))[0])
    monkeypatch.setattr(settings, "BIRTH_DATA_REFINEMENT_ENABLED", True)
    key = str(uuid.uuid4())

    send = MagicMock(side_effect=AssertionError)
    monkeypatch.setattr("celery.app.task.Task.apply_async", send)
    accepted = await client.post(
        f"/api/v1/profiles/{profile_id}/birth-data-refinements",
        headers={"Idempotency-Key": key},
        json=_payload(),
    )
    assert accepted.status_code == 202
    recovered = await client.post(
        f"/api/v1/profiles/{profile_id}/birth-data-refinements",
        headers={"Idempotency-Key": key},
        json=_payload(),
    )
    assert recovered.status_code == 202 and recovered.json() == accepted.json()
    send.assert_not_called()
    assert await db_session.scalar(select(func.count()).select_from(ProfileBirthDataRevision)) == 1


async def test_refinement_status_rejects_non_owner(
    client: AsyncClient,
    db_session: AsyncSession,
) -> None:
    _, profile_id = await _seed_user_profile(db_session)
    other, _ = await _seed_user_profile(db_session)
    client.cookies.set("access_token", create_access_token(str(other))[0])

    response = await client.get(f"/api/v1/profiles/{profile_id}/birth-data-refinement-status")

    assert response.status_code == 403
    assert response.json()["code"] == "profile_not_owned"


async def test_disabled_refinement_rejects_before_write_or_dispatch_but_keeps_reads_available(
    client: AsyncClient,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    user_id, profile_id = await _seed_user_profile(db_session)
    client.cookies.set("access_token", create_access_token(str(user_id))[0])
    monkeypatch.setattr(settings, "BIRTH_DATA_REFINEMENT_ENABLED", False)
    dispatch = MagicMock()
    monkeypatch.setattr("celery.app.task.Task.apply_async", dispatch)

    response = await client.post(
        f"/api/v1/profiles/{profile_id}/birth-data-refinements",
        headers={"Idempotency-Key": str(uuid.uuid4())},
        json=_payload(),
    )

    assert response.status_code == 503
    assert response.json() == {
        "detail": "Birth-data refinement is temporarily disabled",
        "code": "birth_data_refinement_disabled",
    }
    assert await db_session.scalar(select(func.count()).select_from(ProfileBirthDataRevision)) == 0
    dispatch.assert_not_called()

    status_response = await client.get(f"/api/v1/profiles/{profile_id}/birth-data-refinement-status")
    assert status_response.status_code == 200
