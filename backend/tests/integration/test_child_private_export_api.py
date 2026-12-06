from __future__ import annotations

from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.dependencies import get_current_user
from app.main import app
from app.modules.child import models
from app.modules.child.service import accept_full_generation
from tests.integration.test_child_generation_lifecycle import _grant_direct_child_access, _seed_lifecycle

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_setup_database")]


async def test_private_export_is_owner_scoped_archived_read_and_strips_worker_credentials(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed_lifecycle(db_session)
    child = await db_session.get(models.ChildProfile, seed.child_id)
    assert child is not None
    child.status = "archived"
    child.caregiver_context = {"LLM_API_KEY": "never-export", "nested": {"lifecycle_token": "never-export"}}
    await db_session.commit()
    app.dependency_overrides[get_current_user] = lambda: seed.owner_id
    path = f"/api/v1/child/children/{seed.child_id}/export"
    assert (await client.get(path)).status_code == 402
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    monkeypatch.setattr("app.modules.child.router.settings.CHILD_REPORT_ENABLED", False)
    response = await client.get(path)
    assert response.status_code == 200, response.text
    assert response.headers["cache-control"] == "private, no-store"
    assert "attachment" in response.headers["content-disposition"]
    assert response.json()["records"]["child_profiles"][0]["id"] == str(seed.child_id)
    assert "never-export" not in response.text
    app.dependency_overrides[get_current_user] = uuid4
    assert (await client.get(path)).json() == (await client.get(f"/api/v1/child/children/{uuid4()}/export")).json()
    app.dependency_overrides[get_current_user] = lambda: seed.owner_id
    monkeypatch.setattr("app.modules.child.router.settings.APP_ENV", "production")
    denied = await client.get(path)
    assert denied.status_code == 403
    assert "records" not in denied.text


async def test_private_export_includes_only_its_durable_hashed_generation_aliases(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    owner_child = await _seed_lifecycle(db_session)
    foreign_child = await _seed_lifecycle(db_session)

    def dispatch(*, generation_id: UUID) -> str:
        return f"child-generation-{generation_id}"

    generation_ids = []
    for seed, alias in ((owner_child, "private-owner-alias"), (foreign_child, "private-other-alias")):
        target = {
            "owner_user_id": seed.owner_id,
            "child_profile_id": seed.child_id,
            "questionnaire_session_id": seed.questionnaire_id,
        }
        original = await accept_full_generation(db_session, **target, idempotency_key="original", dispatcher=dispatch)
        replay = await accept_full_generation(db_session, **target, idempotency_key=alias, dispatcher=dispatch)
        assert replay.generation_id == original.generation_id
        generation_ids.append(original.generation_id)

    await _grant_direct_child_access(db_session, user_id=owner_child.owner_id)
    app.dependency_overrides[get_current_user] = lambda: owner_child.owner_id
    response = await client.get(f"/api/v1/child/children/{owner_child.child_id}/export")
    assert response.status_code == 200, response.text
    assert response.json()["records"]["child_generation_request_aliases"] == [
        {
            "owner_user_id": str(owner_child.owner_id),
            "generation_id": str(generation_ids[0]),
            "idempotency_key_hash": sha256(b"private-owner-alias").hexdigest(),
        }
    ]
    assert "private-owner-alias" not in response.text
    assert "private-other-alias" not in response.text
