"""Daily retry through ASGI, Beat, Redis and prefork worker; synthetic HTTP only."""

import asyncio
import os
import signal
import sys
from datetime import datetime
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.security import create_access_token
from app.main import app
from app.modules.tarot import repository
from app.modules.tarot.models import TarotAttempt, TarotReading, TarotRequest
from tests.integration.test_tarot_api import BASE, ORIGIN, _verified, api_sockets  # noqa: F401
from tests.integration.test_tarot_storage import _owner, _profile
from tests.unit.test_tarot_guidebook_runtime import _build

pytest_plugins = ("tests.integration.test_tarot_storage",)
pytestmark = pytest.mark.usefixtures("api_sockets")


async def test_daily_failure_retry_keeps_card_and_counts(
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
    root = tmp_path
    headers = {"Authorization": f"Bearer {create_access_token(str(owner))[0]}"}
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
    logs = [root / f"{name}.log" for name in ("worker-fail-once", "beat")]
    try:
        for role, log in zip(("worker-fail-once", "beat"), logs, strict=True):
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
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url=ORIGIN, headers=headers
        ) as client:
            daily_key = {"Idempotency-Key": str(uuid4())}
            first = await client.post(f"{BASE}/daily", json={}, headers=daily_key)
            assert first.status_code == 202
            original = first.json()
            assert len(original["cards"]) == 1
            rid = UUID(original["id"])
            url = f"{BASE}/readings/{rid}"

            async def wait_for(state: str) -> httpx.Response:
                async with asyncio.timeout(45):
                    while True:
                        assert all(proc.returncode is None for proc in processes)
                        response = await client.get(url)
                        assert response.status_code == 200
                        data = response.json()
                        assert data["id"] == str(rid) and data["cards"] == original["cards"]
                        if data["state"] == state:
                            return response
                        assert data["state"] in {"queued", "running"}
                        await asyncio.sleep(1)

            async def counts(states: list[str]) -> None:
                assert (
                    await db.scalar(select(func.count()).select_from(TarotReading).where(TarotReading.user_id == owner))
                    == 1
                )
                assert await db.scalar(
                    select(func.count()).select_from(TarotRequest).where(TarotRequest.user_id == owner)
                ) == len(states)
                attempts = (
                    await db.scalars(
                        select(TarotAttempt)
                        .where(TarotAttempt.reading_id == rid)
                        .order_by(TarotAttempt.no)
                        .execution_options(populate_existing=True)
                    )
                ).all()
                assert [row.state for row in attempts] == states
                assert all(row.usage and row.usage["http_attempts"] == 1 for row in attempts)
                assert (root / "http.count").read_text().splitlines() == ["send"] * len(states)

            failed = (await wait_for("failed")).json()
            assert failed["failure"]["code"] == "provider_error" and failed["body"] is None
            key = {"Idempotency-Key": str(uuid4())}

            async def retry() -> httpx.Response:
                return await client.post(f"{url}/retry", json={"expected_attempt": 1}, headers=key)

            early = await retry()
            assert early.status_code == 429 and early.json()["detail"]["code"] == "retry_wait"
            assert (await client.post(f"{BASE}/daily", json={}, headers=daily_key)).json() == failed
            await counts(["failed"])
            deadline = datetime.fromisoformat(failed["failure"]["retry_after"])
            await asyncio.sleep(max(0, (deadline - await repository.clock(db)).total_seconds()))
            accepted = await retry()
            assert accepted.status_code == 202 and accepted.json() == {**original, "attempt": 2}
            ready = (await wait_for("ready")).json()
            assert ready == {**original, "attempt": 2, "state": "ready", "body": "Celery fixture"}
            replay = await retry()
            assert replay.status_code == 200 and replay.json() == ready
            assert (await client.post(f"{BASE}/daily", json={}, headers=daily_key)).json() == ready
            await counts(["failed", "ready"])
    finally:
        for process in reversed(processes):
            if process.returncode is None:
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 8)
            except TimeoutError:
                os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
    assert (root / "http.count").read_text().splitlines() == ["send", "send"]
