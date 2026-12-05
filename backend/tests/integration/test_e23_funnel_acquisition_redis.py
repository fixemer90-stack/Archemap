"""Acquisition candidate against private, nonpersistent disposable Redis."""

import asyncio
import shutil
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from redis.asyncio import Redis
from redis.exceptions import ConnectionError as RedisConnectionError

from app.modules.analytics import funnel_acquisition
from app.modules.analytics.funnel_acquisition import AcquisitionEpoch, AcquisitionStore


@pytest.fixture
async def acquisition_redis() -> AsyncIterator[Redis]:
    redis_server = shutil.which("redis-server")
    if redis_server is None:
        pytest.skip("redis-server is not installed")
    with TemporaryDirectory(prefix="acq-") as data:
        socket = str(Path(data, "redis.sock"))
        process = await asyncio.create_subprocess_exec(
            redis_server,
            "--port",
            "0",
            "--unixsocket",
            socket,
            "--unixsocketperm",
            "700",
            "--dir",
            data,
            "--save",
            "",
            "--appendonly",
            "no",
            "--maxmemory-policy",
            "noeviction",
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with Redis(unix_socket_path=socket) as client:
                async with asyncio.timeout(3):
                    while True:
                        if process.returncode is not None:
                            pytest.fail("disposable Acquisition Redis exited")
                        try:
                            if await client.ping():
                                break
                        except RedisConnectionError:
                            await asyncio.sleep(0.01)
                yield client
        finally:
            if process.returncode is None:
                process.terminate()
            await process.wait()


async def _now(client: Redis) -> datetime:
    seconds, micros = await client.time()
    return datetime.fromtimestamp(seconds, UTC) + timedelta(microseconds=micros)


async def test_acquisition_consent_route(acquisition_redis: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import settings
    from app.modules.analytics import collector

    app = FastAPI()
    app.include_router(collector.router, prefix="/api/v1")
    store = AcquisitionStore(acquisition_redis, enabled=True)
    epoch = await store.begin_epoch()
    assert epoch is not None
    monkeypatch.setattr(collector, "configured_acquisition", lambda: (store, epoch))
    origin = "https://test.example"
    monkeypatch.setattr(settings, "ALLOWED_ORIGINS", [origin])
    monkeypatch.setattr(settings, "BUSINESS_ACQUISITION_CAPTURE_ENABLED", False)
    path = "/api/v1/analytics/acquisition"
    headers = {"origin": origin, "x-analytics-request": "1", "sec-fetch-site": "same-origin"}
    async with AsyncClient(transport=ASGITransport(app=app), base_url=origin, headers=headers) as client:
        assert (await client.post(path, json={"action": "grant"})).status_code == 404
        monkeypatch.setattr(settings, "BUSINESS_ACQUISITION_CAPTURE_ENABLED", True)
        assert (
            await client.post(path, json={"action": "grant"}, headers={"origin": "https://other.example"})
        ).status_code == 403
        assert (await client.post(path, json={"action": "grant", "browser_id": "overridden"})).status_code == 422
        assert (await client.post(path, json={"action": "observe"})).status_code == 404
        grant = await client.post(path, json={"action": "grant"})
        assert grant.status_code == 204 and grant.headers["cache-control"] == "private, no-store"
        cookie = grant.headers["set-cookie"]
        assert all(
            part in cookie for part in ("HttpOnly", "Secure", "SameSite=strict", "Max-Age=2592000", f"Path={path}")
        )
        assert "Domain=" not in cookie
        browser_id = grant.cookies[collector._ACQUISITION_COOKIE]
        empty_end = await _now(acquisition_redis)
        assert await store.count_distinct(epoch, epoch.started_at, empty_end, covered_through=empty_end) == 0
        for _ in range(2):
            observed = await client.post(path, json={"action": "observe"})
            assert observed.status_code == 204 and "set-cookie" not in observed.headers
        end = await _now(acquisition_redis)
        assert await store.count_distinct(epoch, epoch.started_at, end, covered_through=end) == 1
        monkeypatch.setattr(settings, "BUSINESS_ACQUISITION_CAPTURE_ENABLED", False)
        revoked = await client.post(path, json={"action": "revoke"})
        assert revoked.status_code == 204 and "Max-Age=0" in revoked.headers["set-cookie"]
        monkeypatch.setattr(settings, "BUSINESS_ACQUISITION_CAPTURE_ENABLED", True)
        replay = await client.post(
            path, json={"action": "observe"}, headers={"cookie": f"{collector._ACQUISITION_COOKIE}={browser_id}"}
        )
        assert replay.status_code == 404
        assert await store.count_distinct(epoch, epoch.started_at, end, covered_through=end) == 1


async def _seed_hash(client: Redis, key: str, field: str, value: str | int) -> None:
    await client.execute_command("HSET", key, field, value)  # type: ignore[no-untyped-call]


async def test_default_off_never_creates_capture_state(acquisition_redis: Redis) -> None:
    assert await AcquisitionStore(acquisition_redis).begin_epoch() is None
    assert await acquisition_redis.dbsize() == 0


async def test_counts_only_admitted_random_browser_ids_in_half_open_window(acquisition_redis: Redis) -> None:
    store = AcquisitionStore(acquisition_redis, enabled=True)
    epoch = await store.begin_epoch()
    assert epoch is not None
    browser = str(uuid4())
    assert not await store.observe(epoch, browser, admitted=False)
    assert not await store.observe(epoch, "203.0.113.1", admitted=True)
    assert not await store.observe(epoch, str(uuid4()).upper(), admitted=True)
    empty_end = await _now(acquisition_redis)
    assert await store.count_distinct(epoch, epoch.started_at, empty_end, covered_through=empty_end) == 0
    assert await store.observe(epoch, browser, admitted=True)
    assert await store.observe(epoch, browser, admitted=True)
    one_end = await _now(acquisition_redis)
    assert await store.observe(epoch, str(uuid4()), admitted=True)
    end = await _now(acquisition_redis)
    assert await store.count_distinct(epoch, epoch.started_at, one_end, covered_through=end) == 1
    assert await store.count_distinct(epoch, epoch.started_at, end, covered_through=end) == 2


async def test_exact_cross_day_dedup_at_subsecond_boundaries(
    acquisition_redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    store = AcquisitionStore(acquisition_redis, enabled=True)
    live_epoch = await store.begin_epoch()
    assert live_epoch is not None
    now = await _now(acquisition_redis)
    midnight = now.replace(hour=0, minute=0, second=0, microsecond=0) - timedelta(days=1)
    tick = timedelta(microseconds=1)
    start = midnight - tick
    end = midnight + tick
    first, second, outside = (str(uuid4()) for _ in range(3))
    # Seed synthetic historical rows through Redis, not via a backdating production API.
    epoch = AcquisitionEpoch(live_epoch.token, start - tick)
    origin = datetime(1970, 1, 1, tzinfo=UTC)
    meta = "business:funnel-acquisition:v1:epoch"
    await _seed_hash(acquisition_redis, meta, "start", (epoch.started_at - origin) // tick)
    for when, browser in [
        (start - tick, outside),
        (start, first),
        (midnight, first),
        (midnight, second),
        (end, outside),
    ]:
        stamp = (when - origin) // tick
        day = (when - origin).days
        key = f"business:funnel-acquisition:v1:day:{day}"
        digest = sha256(f"{epoch.token}:{browser}".encode("ascii")).hexdigest()
        await acquisition_redis.zadd(key, {epoch.token: -1, f"{digest}:{stamp}": stamp})
        await _seed_hash(acquisition_redis, meta, str(day % 31), f"{day}:{await acquisition_redis.zcard(key) - 1}")
    assert await store.count_distinct(epoch, start, end, covered_through=end) == 2
    assert await store.count_distinct(epoch, start, midnight, covered_through=end) == 1
    assert await store.count_distinct(epoch, midnight, end, covered_through=end) == 2
    # Each day fits, but expanding the window crosses the shared row budget.
    monkeypatch.setattr(funnel_acquisition, "MAX_OBSERVATIONS", 3)
    assert await store.count_distinct(epoch, start, end, covered_through=end) == 2
    larger_end = end + tick
    assert await store.count_distinct(epoch, start, larger_end, covered_through=larger_end) is None


async def test_requires_full_attested_elapsed_window(acquisition_redis: Redis) -> None:
    store = AcquisitionStore(acquisition_redis, enabled=True)
    epoch = await store.begin_epoch()
    assert epoch is not None
    end = await _now(acquisition_redis)
    assert await store.count_distinct(epoch, epoch.started_at, end, covered_through=None) is None
    assert await store.count_distinct(epoch, epoch.started_at, end, covered_through=epoch.started_at) is None
    start = epoch.started_at - timedelta(microseconds=1)
    assert await store.count_distinct(epoch, start, end, covered_through=end) is None
    future = end + timedelta(hours=1)
    assert await store.count_distinct(epoch, epoch.started_at, future, covered_through=future) is None
    assert await store.count_distinct(epoch, start.replace(tzinfo=None), end, covered_through=end) is None


async def test_dashboard_reader_updates_from_retained_observations_without_manual_dates(
    acquisition_redis: Redis, monkeypatch: pytest.MonkeyPatch
) -> None:
    from app.config import settings
    from app.modules.analytics.funnel_acquisition import read_unique_browsers

    store = AcquisitionStore(acquisition_redis, enabled=True)
    epoch = await store.begin_epoch()
    assert epoch is not None
    empty_end = await _now(acquisition_redis)
    assert await store.observe(epoch, str(uuid4()), admitted=True)
    end = await _now(acquisition_redis)
    endpoint = acquisition_redis.connection_pool.connection_kwargs["path"]
    monkeypatch.setattr(settings, "BUSINESS_ACQUISITION_READ_ENABLED", False)
    monkeypatch.setattr(settings, "BUSINESS_ACQUISITION_REDIS_URL", f"unix://{endpoint}")
    monkeypatch.setattr(settings, "BUSINESS_ACQUISITION_EPOCH_TOKEN", epoch.token)
    monkeypatch.setattr(settings, "BUSINESS_ACQUISITION_EPOCH_STARTED_AT", epoch.started_at)
    try:
        assert await read_unique_browsers(end) is None
        monkeypatch.setattr(settings, "BUSINESS_ACQUISITION_READ_ENABLED", True)
        monkeypatch.setattr(settings, "BUSINESS_ACQUISITION_REDIS_URL", None)
        assert await read_unique_browsers(end) is None
        monkeypatch.setattr(settings, "BUSINESS_ACQUISITION_REDIS_URL", f"unix://{endpoint}")
        assert await read_unique_browsers(empty_end) is None
        assert await read_unique_browsers(end) == 1
        assert await store.observe(epoch, str(uuid4()), admitted=True)
        later = await _now(acquisition_redis)
        assert await read_unique_browsers(later) == 2
        assert await read_unique_browsers(later, start=end) == 1
        assert await read_unique_browsers(end, start=end) is None
        assert await store.invalidate_epoch(epoch)
        assert await read_unique_browsers(end) is None
    finally:
        pool = funnel_acquisition._read_client(f"unix://{endpoint}")
        await pool.aclose()
        funnel_acquisition._read_client.cache_clear()


async def test_missing_bucket_fails_closed_instead_of_recreating_it(acquisition_redis: Redis) -> None:
    store = AcquisitionStore(acquisition_redis, enabled=True)
    epoch = await store.begin_epoch()
    assert epoch is not None
    browser = str(uuid4())
    assert await store.observe(epoch, browser, admitted=True)
    end = await _now(acquisition_redis)
    [bucket] = await acquisition_redis.keys("business:funnel-acquisition:v1:day:*")
    assert 0 < await acquisition_redis.ttl(bucket) <= 31 * 86400
    assert all(browser.encode() not in member for member in await acquisition_redis.zrange(bucket, 0, -1))
    await acquisition_redis.delete(bucket)
    assert await store.count_distinct(epoch, epoch.started_at, end, covered_through=end) is None
    assert not await store.observe(epoch, browser, admitted=True)
    assert not await acquisition_redis.exists(bucket)


async def test_epoch_invalidates_after_reset_and_rejects_stale_invalidation(acquisition_redis: Redis) -> None:
    store = AcquisitionStore(acquisition_redis, enabled=True)
    old = await store.begin_epoch()
    assert old is not None
    end = await _now(acquisition_redis)
    # Synthetic evidence left by a different Redis process, even if restored, is inadmissible.
    await _seed_hash(acquisition_redis, "business:funnel-acquisition:v1:epoch", "run", "f" * 40)
    assert await store.count_distinct(old, old.started_at, end, covered_through=end) is None
    assert not await store.observe(old, str(uuid4()), admitted=True)
    await acquisition_redis.flushdb()
    assert await store.count_distinct(old, old.started_at, end, covered_through=end) is None
    current = await store.begin_epoch()
    assert current is not None
    assert not await store.invalidate_epoch(old)
    end = await _now(acquisition_redis)
    assert await store.count_distinct(current, current.started_at, end, covered_through=end) == 0
    assert await store.invalidate_epoch(current)
    assert await store.count_distinct(current, current.started_at, end, covered_through=end) is None


async def test_write_capacity_marks_day_unavailable(acquisition_redis: Redis, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(funnel_acquisition, "MAX_OBSERVATIONS", 1)
    store = AcquisitionStore(acquisition_redis, enabled=True)
    epoch = await store.begin_epoch()
    assert epoch is not None
    assert await store.observe(epoch, str(uuid4()), admitted=True)
    assert not await store.observe(epoch, str(uuid4()), admitted=True)
    end = await _now(acquisition_redis)
    assert await store.count_distinct(epoch, epoch.started_at, end, covered_through=end) is None
