"""Best-effort count of observed landing responses; never a traffic total."""

import asyncio
import logging
from datetime import UTC, date, datetime, time, timedelta
from functools import cache
from zoneinfo import ZoneInfo

from pydantic import BaseModel, PositiveInt
from redis.asyncio import Redis
from redis.asyncio.retry import Retry
from redis.backoff import NoBackoff
from redis.exceptions import RedisError
from starlette.datastructures import Headers
from starlette.responses import Response
from starlette.types import ASGIApp, Receive, Scope, Send

from app.config import settings

_MOSCOW = ZoneInfo("Europe/Moscow")
_RETENTION_DAYS = 30  # expiry is 30 days from the start of the bucket, not its last write
_PREFIX = "business:landing-documents:v1:"
_SIGNAL_PATH = "/_internal/landing-document"
_WRITE = """
redis.call('INCR', KEYS[1])
redis.call('EXPIREAT', KEYS[1], ARGV[1])
"""


class _SignalAccessLogFilter(logging.Filter):
    def filter(self, record: logging.LogRecord) -> bool:
        # Uvicorn h11 and httptools both put the target in argument 3.
        args = record.args
        if isinstance(args, tuple) and len(args) == 5 and isinstance(path := args[2], str):
            return path.partition("?")[0] != _SIGNAL_PATH
        return True


_LOG_FILTER = _SignalAccessLogFilter()


def omit_signal_access_log() -> None:
    logging.getLogger("uvicorn.access").addFilter(_LOG_FILTER)


class LandingDocuments(BaseModel):
    through_date: date
    observed: PositiveInt | None = None


def _redis() -> Redis:
    url = settings.LANDING_DOCUMENT_REDIS_URL
    if not url:
        raise ValueError("landing document storage is not configured")
    return _redis_for_url(url)


@cache
def _redis_for_url(url: str) -> Redis:
    # Never put these buckets in the persistent application/Celery Redis.
    return Redis.from_url(
        url,
        decode_responses=True,
        max_connections=8,
        retry=Retry(NoBackoff(), 0),
    )


def _key(day: date) -> str:
    return f"{_PREFIX}{day.isoformat()}"


async def read_landing_documents(
    now: datetime, *, start: datetime | None = None, end: datetime | None = None
) -> LandingDocuments:
    today = now.astimezone(_MOSCOW).date()
    day = (end - timedelta(microseconds=1)).astimezone(_MOSCOW).date() if end is not None else today
    result = LandingDocuments(through_date=day)
    if not settings.LANDING_DOCUMENT_COUNTER_ENABLED:
        return result
    first = today - timedelta(days=_RETENTION_DAYS - 1)
    if start is not None:
        local_start = start.astimezone(_MOSCOW)
        if local_start.time() != time.min or (
            end is not None and end < now and end.astimezone(_MOSCOW).time() != time.min
        ):
            return result  # These buckets cannot answer non-Moscow calendar boundaries.
        first = max(first, local_start.date())
    if day < first:
        return result
    try:
        async with asyncio.timeout(0.25):
            values = await _redis().mget([_key(day - timedelta(days=i)) for i in range((day - first).days + 1)])
        counts = [int(value) for value in values if value is not None]
        total = sum(counts)
        if counts and min(counts) > 0 and total <= 2**53 - 1:
            result.observed = total
    except (RedisError, OSError, TimeoutError, ValueError):
        pass
    # Missing/expired days, off periods and write failures are not proven zeros.
    return result


class LandingDocumentSignalMiddleware:
    """Receive an empty signal on the private service network, before API middleware."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] != _SIGNAL_PATH:
            await self.app(scope, receive, send)
            return
        headers = Headers(scope=scope)
        status = 404
        if (
            settings.LANDING_DOCUMENT_COUNTER_ENABLED
            and scope["method"] == "POST"
            and scope.get("raw_path") == _SIGNAL_PATH.encode()
            and not scope.get("query_string")
            and headers.getlist("x-astrotype-landing-signal") == ["1"]
            and not any(name in headers for name in ("origin", "cookie", "authorization", "transfer-encoding"))
            and headers.get("content-length", "0") == "0"
        ):
            day = datetime.now(UTC).astimezone(_MOSCOW).date()
            expires = datetime.combine(day + timedelta(days=_RETENTION_DAYS), time.min, _MOSCOW)
            try:
                async with asyncio.timeout(0.25):
                    await _redis().eval(_WRITE, 1, _key(day), int(expires.timestamp()))
                status = 204
            except (RedisError, OSError, TimeoutError, ValueError):
                status = 503
        await Response(status_code=status, headers={"Cache-Control": "no-store"})(scope, receive, send)
