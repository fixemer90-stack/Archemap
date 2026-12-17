"""Post-commit fast path with a stalled, then unavailable broker."""

import asyncio
import threading
from collections.abc import AsyncIterator
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.core.security import create_access_token
from app.main import app
from app.modules.tarot import dispatch
from app.modules.tarot.models import TarotAttempt
from app.modules.tarot.recovery import collect_due
from app.modules.users.models import User
from tests.integration.test_tarot_api import BASE, ORIGIN, _verified
from tests.integration.test_tarot_api import api_sockets as api_sockets
from tests.integration.test_tarot_storage import _owner, _profile
from tests.unit.test_tarot_guidebook_runtime import _build
from workers.tasks.tarot import interpret_attempt

pytest_plugins = ("tests.integration.test_tarot_storage",)
pytestmark = pytest.mark.usefixtures("api_sockets")


@pytest.fixture
async def dispatch_owner(tarot_session: AsyncSession) -> AsyncIterator[UUID]:
    db = tarot_session
    owner = await _owner(db)
    await _verified(db, owner)
    await _profile(db, owner)
    await db.commit()
    try:
        yield owner
    finally:
        # A stalled publish leaves a queued job eligible for the next test's beat after 60s.
        await db.rollback()
        await db.execute(delete(User).where(User.id == owner))
        await db.commit()


@pytest.mark.parametrize("route", ["daily", "readings"])
async def test_stalled_publish_leaves_committed_cards_and_recovery(
    tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, route: str, dispatch_owner: UUID
) -> None:
    db = tarot_session
    owner = dispatch_owner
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

    started, release, finished = threading.Event(), threading.Event(), threading.Event()
    calls: list[tuple[list[str], bool]] = []

    def stalled(*, args: list[str], retry: bool) -> None:
        calls.append((args, retry))
        started.set()
        release.wait(10)
        finished.set()
        raise ConnectionError("synthetic broker failure")

    monkeypatch.setattr(interpret_attempt, "apply_async", stalled)
    headers = {"Authorization": f"Bearer {create_access_token(str(owner))[0]}", "Idempotency-Key": str(uuid4())}
    body = {} if route == "daily" else {"spread": "single", "question": "Как подготовиться к встрече?"}
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers=headers) as client:
        scheduled: list[UUID] = []
        enqueue = dispatch.enqueue

        def record(attempt_id: UUID) -> None:
            scheduled.append(attempt_id)
            enqueue(attempt_id)

        monkeypatch.setattr(dispatch, "enqueue", record)
        commit = AsyncSession.commit

        async def fail_admission(session: AsyncSession) -> None:
            if any(isinstance(row, TarotAttempt) for row in session.identity_map.values()):
                raise SQLAlchemyError("synthetic commit failure")
            await commit(session)

        with monkeypatch.context() as fault:
            fault.setattr(AsyncSession, "commit", fail_admission)
            rejected = await client.post(f"{BASE}/{route}", json=body)
            assert rejected.status_code == 503
            assert not scheduled
        try:
            accepted = await client.post(f"{BASE}/{route}", json=body)
            assert accepted.status_code == 202
            assert await asyncio.to_thread(started.wait, 2)
            saved = accepted.json()
            assert saved["cards"] and saved["state"] == "queued"
            attempt = await db.scalar(select(TarotAttempt).where(TarotAttempt.reading_id == UUID(saved["id"])))
            assert attempt is not None and attempt.dispatch_at is None
            replay = await client.post(f"{BASE}/{route}", json=body)
            assert replay.status_code == 200 and replay.json() == saved
            assert scheduled == [attempt.id]
            assert calls == [([str(attempt.id)], False)]
            assert not finished.is_set()
        finally:
            release.set()
        assert await asyncio.to_thread(finished.wait, 2)
        assert (await client.get(f"{BASE}/readings/{saved['id']}")).json() == saved
        assert db.bind is not None
        assert attempt.id in await collect_due(async_sessionmaker(db.bind))
