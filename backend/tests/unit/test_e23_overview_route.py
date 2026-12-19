from datetime import datetime
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI, HTTPException
from httpx import ASGITransport, AsyncClient
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import api_router
from app.dependencies import get_current_superuser
from app.modules.admin import router as admin
from app.modules.analytics.tarot_health import TarotHealth


@pytest.mark.parametrize("path", ["overview", "tarot-health"])
async def test_business_overview_is_mounted_and_requires_authentication(path: str) -> None:
    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.get(f"/api/v1/admin/business/{path}")
    assert response.status_code == 401


@pytest.mark.parametrize("allowed", [False, True])
async def test_tarot_health_is_admin_only_and_not_cached(monkeypatch: pytest.MonkeyPatch, allowed: bool) -> None:
    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")
    calls: list[str] = []

    async def authorize() -> UUID:
        if not allowed:
            raise HTTPException(status_code=403)
        return uuid4()

    async def session() -> AsyncSession:
        calls.append("session")
        return AsyncSession()

    async def snapshot(_db: AsyncSession, as_of: datetime) -> TarotHealth:
        calls.append("snapshot")
        return TarotHealth(
            as_of=as_of,
            daily_created=0,
            question_created=0,
            ready_attempts=0,
            failed_attempts=0,
            unknown_outcomes=0,
            queued=0,
            overdue_queued=0,
            running=0,
            expired_leases=0,
        )

    app.dependency_overrides[get_current_superuser] = authorize
    app.dependency_overrides[admin.business_read_session] = session
    monkeypatch.setattr(admin, "read_tarot_health", snapshot)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://testserver") as client:
        response = await client.get("/api/v1/admin/business/tarot-health")
    if allowed:
        assert response.status_code == 200 and response.headers["Cache-Control"] == "no-store"
        assert response.json()["daily_created"] == 0
        assert calls == ["session", "snapshot"]
    else:
        assert response.status_code == 403
        assert not calls
