"""S11: on fresh E27 sockets run pytest --noconftest -qs tests/integration/benchmark_tarot_admission.py."""

import asyncio
import json
from pathlib import Path
from time import perf_counter
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.core.security import create_access_token
from app.main import app
from app.modules.tarot.interpret import interpret
from app.modules.tarot.models import TarotAttempt, TarotReading
from app.modules.users.models import User
from tests.integration.test_tarot_api import BASE, ORIGIN, _verified, api_sockets
from tests.integration.test_tarot_provider import ENDPOINTS, _reply
from tests.integration.test_tarot_storage import _owner, _profile
from tests.unit.test_tarot_guidebook_runtime import _build

pytest_plugins = ("tests.integration.test_tarot_storage",)
pytestmark = pytest.mark.usefixtures(api_sockets.__name__)
OWNERS, CLIENTS, DELAY = 100, 5, 10


async def test_admission(tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    db = tarot_session
    assert db.bind is not None and await db.scalar(select(User.id).limit(1)) is None
    sessions = async_sessionmaker(db.bind, expire_on_commit=False)
    digest, _ = _build(tmp_path, "synthetic")
    monkeypatch.setenv("TAROT_GUIDEBOOK_RESOURCE_ROOT", str(tmp_path))
    for key, value in {
        "TAROT_ENABLED": True,
        "TAROT_GENERATION_ENABLED": True,
        "LLM_ENABLED": True,
        "LLM_PROVIDER": "deepseek",
        "LLM_API_KEY": "synthetic-not-used",
        "LLM_MODEL": "fixture-model",
        "TAROT_GUIDEBOOK_RESOURCE_SHA256": digest,
    }.items():
        monkeypatch.setattr(settings, key, value)
    owners = {}
    for _ in range(OWNERS):
        owner = await _owner(db)
        await _verified(db, owner)
        owners[owner] = await _profile(db, owner)
    await db.commit()
    assert len(owners) == OWNERS
    headers = {uid: {"Authorization": f"Bearer {create_access_token(str(uid))[0]}"} for uid in owners}
    timings: list[float] = []
    delays: list[float] = []
    saved = {}

    async def delayed(request: httpx.Request) -> httpx.Response:
        start = perf_counter()
        await asyncio.sleep(DELAY)
        delays.append(perf_counter() - start)
        return httpx.Response(200, json=_reply(json.dumps({"body": "Синтетический ответ"})))

    async def worker(reading: UUID) -> None:
        async with sessions() as session:
            attempt = (await session.scalars(select(TarotAttempt.id).where(TarotAttempt.reading_id == reading))).one()
        await interpret(sessions, attempt)

    async def client_lane(index: int, workers: asyncio.TaskGroup) -> None:
        transport = httpx.ASGITransport(app=app, client=(f"192.0.2.{index + 1}", 1234))
        async with httpx.AsyncClient(transport=transport, base_url=ORIGIN) as client:
            for uid in list(owners)[index::CLIENTS]:
                auth = {**headers[uid], "Idempotency-Key": str(uuid4())}
                start = perf_counter()
                response = await client.post(
                    f"{BASE}/readings", headers=auth, json={"question": "Что важно сегодня?", "spread": "relationship"}
                )
                data = response.json()
                timings.append(perf_counter() - start)
                assert response.status_code == 202, data
                assert data["cards"] and data["body"] is None
                reading = UUID(data["id"])
                saved[reading] = (uid, data["cards"])
                workers.create_task(worker(reading))

    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(ENDPOINTS["deepseek"]).mock(side_effect=delayed)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url=ORIGIN) as setup:
            for uid, profile in owners.items():
                result = await setup.post(
                    f"{BASE}/context/confirm", headers=headers[uid], json={"profile_id": str(profile)}
                )
                assert result.status_code == 200, result.text
        async with asyncio.TaskGroup() as workers, asyncio.TaskGroup() as clients:
            for index in range(CLIENTS):
                clients.create_task(client_lane(index, workers))
        assert route.call_count == len(delays) == OWNERS and min(delays) >= DELAY
    rows = (await db.scalars(select(TarotReading))).all()
    assert len(rows) == len(saved) == len(timings) == OWNERS
    for row in rows:
        assert row.state == "ready" and saved[row.id] == (row.user_id, row.cards)
    timings.sort()
    p95 = timings[94]  # Nearest rank, fixed sample of 100.
    print(
        json.dumps(
            {
                "accepted": len(rows),
                "clients": CLIENTS,
                "mock_calls": len(delays),
                "min_delay_s": min(delays),
                "p50_s": timings[49],
                "p95_s": p95,
                "max_s": timings[-1],
            }
        )
    )
    assert p95 < 2
