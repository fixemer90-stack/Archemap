import asyncio
import logging
import re
import shutil
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis

from app.config import settings
from app.main import create_app
from app.modules.analytics import landing_documents as landing


def test_only_internal_signal_is_omitted_from_uvicorn_access_log(caplog: pytest.LogCaptureFixture) -> None:
    create_app()
    with caplog.at_level(logging.INFO, logger="uvicorn.access"):
        logger = logging.getLogger("uvicorn.access")
        for path in ("/_internal/landing-document?private=sentinel", "/api/v1/health"):
            logger.info('%s - "%s %s HTTP/%s" %d', "peer", "POST", path, "1.1", 204)
    assert [record.getMessage() for record in caplog.records if record.name == "uvicorn.access"] == [
        'peer - "POST /api/v1/health HTTP/1.1" 204'
    ]


async def test_internal_signal_defaults_off_without_opening_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "LANDING_DOCUMENT_COUNTER_ENABLED", False)

    def forbidden() -> None:
        pytest.fail("disabled counter must not acquire Redis")

    monkeypatch.setattr(landing, "_redis", forbidden)
    app = FastAPI()
    app.add_middleware(landing.LandingDocumentSignalMiddleware)
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://backend") as client:
        signal = await client.post("/_internal/landing-document", headers={"X-Astrotype-Landing-Signal": "1"})
    assert signal.status_code == 404
    assert (await landing.read_landing_documents(datetime(2026, 11, 26, 21, tzinfo=UTC))).model_dump() == {
        "through_date": date(2026, 11, 27),
        "observed": None,
    }


async def test_malformed_internal_signals_never_touch_storage(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "LANDING_DOCUMENT_COUNTER_ENABLED", True)

    def forbidden() -> None:
        pytest.fail("non-internal signal must not acquire Redis")

    monkeypatch.setattr(landing, "_redis", forbidden)
    app = FastAPI()
    app.add_middleware(landing.LandingDocumentSignalMiddleware)
    headers = {"X-Astrotype-Landing-Signal": "1"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://backend") as client:
        for response in (
            await client.get("/_internal/landing-document", headers=headers),
            await client.post("/_internal/landing-document"),
            await client.post("/_internal/landing-document?private=1", headers=headers),
            await client.post("/_internal/landing-document", headers={**headers, "Origin": "https://astrotype.ru"}),
        ):
            assert response.status_code == 404


async def test_disposable_redis_keeps_only_expiring_daily_total(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    executable = shutil.which("redis-server")
    if executable is None:
        pytest.skip("redis-server is not installed")
    # Bind only a throwaway Unix socket; no ambient Redis URL or persistent files.
    socket = tmp_path.parent / "s05.sock"  # Unix socket paths have a small OS limit.
    process = await asyncio.create_subprocess_exec(
        executable,
        "--port",
        "0",
        "--unixsocket",
        str(socket),
        "--unixsocketperm",
        "700",
        "--save",
        "",
        "--appendonly",
        "no",
        stdout=asyncio.subprocess.DEVNULL,
        stderr=asyncio.subprocess.DEVNULL,
    )
    try:
        async with asyncio.timeout(3):
            while not socket.exists():
                assert process.returncode is None
                await asyncio.sleep(0.02)
        async with Redis.from_url(f"unix://{socket}", decode_responses=True) as redis:
            monkeypatch.setattr(landing, "_redis", lambda: redis)
            monkeypatch.setattr(settings, "LANDING_DOCUMENT_COUNTER_ENABLED", True)
            app = FastAPI()
            app.add_middleware(landing.LandingDocumentSignalMiddleware)
            started = datetime.now(UTC)
            assert (await landing.read_landing_documents(started)).observed is None
            async with AsyncClient(transport=ASGITransport(app=app), base_url="http://backend") as client:

                async def emit() -> int:
                    return (
                        await client.post(
                            "/_internal/landing-document",
                            headers={
                                "X-Astrotype-Landing-Signal": "1",
                                "Referer": "https://test.invalid/sentinel",
                            },
                        )
                    ).status_code

                assert await asyncio.gather(*(emit() for _ in range(20))) == [204] * 20
                keys = await redis.keys("*")
                moscow = ZoneInfo("Europe/Moscow")
                assert 1 <= len(keys) <= 2  # a test starting at midnight can cross the day boundary
                total = 0
                for key in keys:
                    assert isinstance(key, str)
                    assert re.fullmatch(r"business:landing-documents:v1:\d{4}-\d{2}-\d{2}", key)
                    day = date.fromisoformat(key.rsplit(":", 1)[1])
                    expires = datetime.combine(day + timedelta(days=30), time.min, moscow)
                    assert await redis.expiretime(key) == int(expires.timestamp())
                    value = await redis.get(key)
                    assert isinstance(value, str)
                    total += int(value)
                assert total == (await landing.read_landing_documents(datetime.now(UTC))).observed == 20
                process.terminate()
                await process.wait()
                assert await emit() == 503
                assert (await landing.read_landing_documents(datetime.now(UTC))).observed is None
    finally:
        if process.returncode is None:
            process.terminate()
            await process.wait()
