"""Default-off persistence candidate for observed, consented public browsers.

This is not a producer or consent policy. The trusted caller must admit only
approved public observations, using a CSPRNG browser UUID (never a fingerprint
or an account-derived ID). The dashboard counts retained observations; it makes
no claim of uninterrupted capture or complete traffic.

Use a dedicated standalone volatile Redis (no AOF/RDB/backups or eviction),
with restricted key access, no command/payload logging, aligned host clocks,
and no automatic write replay. Epochs are invalidated on a Redis run change.
The candidate's hard bounds are not a retention or deployment approval.
"""

import asyncio
import re
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from functools import cache
from hashlib import sha256
from uuid import uuid4

from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError

from app.config import settings

MAX_LOOKBACK = timedelta(days=30)
MAX_OBSERVATIONS = 10_000  # Per write bucket and per query, not unique browsers.
_TIMEOUT = 0.25
_PREFIX = "business:funnel-acquisition:v1:"
_META = _PREFIX + "epoch"
_ORIGIN = datetime(1970, 1, 1, tzinfo=UTC)
_US = timedelta(microseconds=1)
_BROWSER_ID = re.compile(r"[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}")

_CLOCK_AND_RUN = """
local clock = redis.call('TIME')
local now = tonumber(clock[1]) * 1000000 + tonumber(clock[2])
local run_id = string.match(redis.call('INFO', 'server'), 'run_id:(%x+)')
if not run_id then return nil end
"""
_BEGIN = (
    _CLOCK_AND_RUN
    + """
redis.call('DEL', KEYS[1])
redis.call('HSET', KEYS[1], 'run', run_id, 'token', ARGV[1], 'start', string.format('%.0f', now))
return now
"""
)
_EPOCH = (
    _CLOCK_AND_RUN
    + """
local token = ARGV[1]
local epoch = redis.call('HMGET', KEYS[1], 'token', 'run', 'start')
if epoch[1] ~= token or epoch[2] ~= run_id then return nil end
local start = tonumber(epoch[3])
if not start or now < start then return nil end
"""
)
_INVALIDATE = (
    _EPOCH
    + """
return redis.call('DEL', KEYS[1])
"""
)
_BUCKET = """
local prefix = ARGV[2]
local retention_days = tonumber(ARGV[3])
local cap = tonumber(ARGV[4])
local day_us = 86400000000
-- 31 slots cover every UTC date intersecting the last 30 elapsed days.
local function check_bucket(day)
    local key = prefix .. 'day:' .. day
    local slot = tostring(day % (retention_days + 1))
    local index = redis.call('HGET', KEYS[1], slot)
    local date, count
    if index then
        date, count = string.match(index, '^(%d+):(-?%d+)$')
        if not date then return nil end
    end
    local sentinel = redis.call('ZSCORE', key, token)
    if tonumber(date) == day then
        count = tonumber(count)
        if count < 0 or count > cap or sentinel ~= '-1' or redis.call('ZCARD', key) ~= count + 1 then
            return nil
        end
        return key, slot, count
    end
    if sentinel then return nil end  -- Current-epoch bucket without its integrity index.
    return key, slot, 0
end
"""
_OBSERVE = (
    _EPOCH
    + _BUCKET
    + """
if now >= tonumber(ARGV[6]) then return nil end
if ARGV[7] and redis.call('EXISTS', prefix .. 'consent:' .. ARGV[5]) == 0 then return 0 end
local day = math.floor(now / day_us)
local key, slot, count = check_bucket(day)
if not key then return nil end
local stamp = string.format('%.0f', now)
local member = ARGV[5] .. ':' .. stamp
if count > 0 and redis.call('ZSCORE', key, member) then return 1 end
if count >= cap then
    redis.call('HSET', KEYS[1], slot, day .. ':-1')
    return nil
end
if count == 0 then redis.call('DEL', key) end  -- Discard the previous epoch's same-day bucket.
redis.call('ZADD', key, -1, token, stamp, member)
redis.call('EXPIREAT', key, (day + retention_days + 1) * 86400)
redis.call('HSET', KEYS[1], slot, day .. ':' .. (count + 1))
return 1
"""
)
_COUNT = (
    _EPOCH
    + _BUCKET
    + """
local lo, hi = tonumber(ARGV[5]), tonumber(ARGV[6])
if ARGV[7] == 'retained' then
    lo = math.max(lo, start, now - retention_days * day_us)
    hi = math.min(hi, now)
end
if lo >= hi then return nil end
if lo < start or lo < now - retention_days * day_us or hi > now then return nil end
local lower, upper = string.format('%.0f', lo), '(' .. string.format('%.0f', hi)
local remaining = cap
local seen, distinct = {}, 0
for day = math.floor(lo / day_us), math.floor((hi - 1) / day_us) do
    local key, _, count = check_bucket(day)
    if not key then return nil end
    if count > 0 then
        local rows = redis.call('ZRANGEBYSCORE', key, lower, upper, 'LIMIT', 0, remaining + 1)
        if #rows > remaining then return nil end
        remaining = remaining - #rows
        for _, member in ipairs(rows) do
            local digest = string.match(member, '^(%x+):%d+$')
            if not digest or #digest ~= 64 then return nil end
            if not seen[digest] then
                seen[digest] = true
                distinct = distinct + 1
            end
        end
    end
end
return distinct
"""
)


@dataclass(frozen=True, slots=True)
class AcquisitionEpoch:
    """Receipt for one continuous capture attempt, not itself proof of coverage."""

    token: str
    started_at: datetime


def _timestamp(value: datetime) -> int:
    if value.utcoffset() is None:
        raise ValueError("Acquisition timestamps must be timezone aware")
    stamp = (value.astimezone(UTC) - _ORIGIN) // _US
    if not 0 <= stamp < 2**53:
        raise ValueError("Acquisition timestamp outside Redis exact integer range")
    return stamp


class AcquisitionStore:
    def __init__(self, client: Redis, *, enabled: bool = False) -> None:
        self._client = client
        self._enabled = enabled is True

    async def _eval(self, script: str, *args: str | int, read_only: bool = False) -> int | None:
        try:
            async with asyncio.timeout(_TIMEOUT):
                # redis-py 6.4 shares sync eval annotations; the async command is untyped.
                result = await self._client.execute_command(  # type: ignore[no-untyped-call]
                    "EVAL_RO" if read_only else "EVAL", script, 1, _META, *args
                )
        except (RedisError, OSError, TimeoutError):
            return None
        return result if type(result) is int else None

    async def begin_epoch(self) -> AcquisitionEpoch | None:
        """Explicitly supersede the old receipt; never auto-start or backdate."""
        if not self._enabled:
            return None
        token = uuid4().hex
        started = await self._eval(_BEGIN, token)
        return None if started is None else AcquisitionEpoch(token, _ORIGIN + started * _US)

    async def invalidate_epoch(self, epoch: AcquisitionEpoch) -> bool:
        """Stop accepting this receipt; bucket data still expires on its original TTL."""
        if not self._enabled:
            return False
        return await self._eval(_INVALIDATE, epoch.token) == 1

    async def observe(self, epoch: AcquisitionEpoch, browser_id: str, *, admitted: bool) -> bool:
        """Append at Redis wall time; false includes rejected and unknown outcomes."""
        if not self._enabled or admitted is not True or not isinstance(browser_id, str):
            return False
        if len(browser_id) != 36 or not _BROWSER_ID.fullmatch(browser_id):
            return False
        digest = sha256(f"{epoch.token}:{browser_id}".encode("ascii")).hexdigest()
        deadline = _timestamp(datetime.now(UTC) + timedelta(seconds=_TIMEOUT))
        result = await self._eval(_OBSERVE, epoch.token, _PREFIX, MAX_LOOKBACK.days, MAX_OBSERVATIONS, digest, deadline)
        return result == 1

    async def observe_consented(self, epoch: AcquisitionEpoch, browser_id: str) -> int | None:
        if not self._enabled or not valid_browser_id(browser_id):
            return 0
        digest = _browser_digest(epoch.token, browser_id)
        deadline = _timestamp(datetime.now(UTC) + timedelta(seconds=_TIMEOUT))
        return await self._eval(
            _OBSERVE, epoch.token, _PREFIX, MAX_LOOKBACK.days, MAX_OBSERVATIONS, digest, deadline, 1
        )

    async def grant_browser(self, epoch: AcquisitionEpoch, browser_id: str) -> bool:
        script = (
            _EPOCH
            + """
local bucket = ARGV[4] .. math.floor(now / 60000000)
local requests = redis.call('INCR', bucket)
if requests == 1 then redis.call('EXPIRE', bucket, 120) end
if requests > 20 then return 0 end
return redis.call('SET', ARGV[2], '1', 'NX', 'EX', ARGV[3]) and 1 or 0
"""
        )
        key = _PREFIX + "consent:" + _browser_digest(epoch.token, browser_id)
        return await self._eval(script, epoch.token, key, int(MAX_LOOKBACK.total_seconds()), _PREFIX + "grant:") == 1

    async def revoke_browser(self, epoch: AcquisitionEpoch, browser_id: str) -> bool:
        key = _PREFIX + "consent:" + _browser_digest(epoch.token, browser_id)
        return await self._eval("return redis.call('DEL', ARGV[1])", key) in (0, 1)

    async def count_distinct(
        self,
        epoch: AcquisitionEpoch,
        start: datetime,
        end: datetime,
        *,
        covered_through: datetime | None,
    ) -> int | None:
        """Exact browser IDs in [start, end), or None if not fully admissible.

        ``covered_through`` is the trusted exclusive endpoint of demonstrated
        continuous capture starting at this epoch. It is not 'now' by default.
        In admitted windows, zero means no qualifying observations, not no visits.
        """
        if not self._enabled or covered_through is None:
            return None
        try:
            lo, hi = _timestamp(start), _timestamp(end)
            if not _timestamp(epoch.started_at) <= lo < hi <= _timestamp(covered_through):
                return None
        except (ValueError, OverflowError):
            return None
        if hi - lo > MAX_LOOKBACK // _US:
            return None
        return await self._eval(
            _COUNT, epoch.token, _PREFIX, MAX_LOOKBACK.days, MAX_OBSERVATIONS, lo, hi, read_only=True
        )

    async def count_retained(
        self, epoch: AcquisitionEpoch, end: datetime, *, start: datetime | None = None
    ) -> int | None:
        """Deduplicate retained observations in all time or in the selected window."""
        if not self._enabled:
            return None
        try:
            lo, hi = _timestamp(start) if start is not None else 0, _timestamp(end)
        except (ValueError, OverflowError):
            return None
        result = await self._eval(
            _COUNT, epoch.token, _PREFIX, MAX_LOOKBACK.days, MAX_OBSERVATIONS, lo, hi, "retained", read_only=True
        )
        return result or None


@cache
def _read_client(url: str) -> Redis:
    return Redis.from_url(url, max_connections=8, retry=Retry(NoBackoff(), 0))


def valid_browser_id(value: str) -> bool:
    return len(value) == 36 and _BROWSER_ID.fullmatch(value) is not None


def _browser_digest(token: str, browser_id: str) -> str:
    return sha256(f"{token}:{browser_id}".encode("ascii")).hexdigest()


def configured_acquisition() -> tuple[AcquisitionStore, AcquisitionEpoch] | None:
    url = settings.BUSINESS_ACQUISITION_REDIS_URL
    token = settings.BUSINESS_ACQUISITION_EPOCH_TOKEN
    start = settings.BUSINESS_ACQUISITION_EPOCH_STARTED_AT
    if not url or url in (settings.REDIS_URL, settings.LANDING_DOCUMENT_REDIS_URL) or start is None:
        return None
    if token is None or not re.fullmatch(r"[0-9a-f]{12}4[0-9a-f]{3}[89ab][0-9a-f]{15}", token):
        return None
    try:
        return AcquisitionStore(_read_client(url), enabled=True), AcquisitionEpoch(token, start)
    except (ValueError, RedisError):
        return None


async def read_unique_browsers(end: datetime, *, start: datetime | None = None) -> int | None:
    """Overview adapter; never opens an epoch or writes observations."""
    if not settings.BUSINESS_ACQUISITION_READ_ENABLED:
        return None
    configured = configured_acquisition()
    if configured is None:
        return None
    store, epoch = configured
    return await store.count_retained(epoch, end, start=start)
