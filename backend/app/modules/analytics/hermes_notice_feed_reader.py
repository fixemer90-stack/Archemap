"""Restricted E23 server-side stdin/stdout command; run with an isolated Python."""

import asyncio
import json
import os
import re
import signal
import sys
from datetime import UTC, datetime
from pathlib import Path
from types import FrameType
from typing import Never

_PREFIX = "BUSINESS_HERMES_NOTICE_FEED_"
_DB_ROLE = "archemap_hermes_notice"
_PAGE_SIZE = 50
_REQUEST_BYTES = 512
_REPLY_BYTES = 32 * 1024
_DEADLINE_SECONDS = 4
_TIME_FORMAT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)
_CURSOR_TIMES = ("active_since", "through", "expires_at", "after_created_at")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError
        result[key] = value
    return result


def _reject_constant(_value: str) -> Never:
    raise ValueError


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str) or not _TIME_FORMAT.fullmatch(value):
        raise ValueError
    return datetime.fromisoformat(value).astimezone(UTC)


async def _page(raw: bytes) -> bytes:
    if len(raw) > _REQUEST_BYTES:
        raise ValueError
    request = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_object, parse_constant=_reject_constant)
    if not isinstance(request, dict) or request.keys() != {"active_since", "limit", "cursor"}:
        raise ValueError
    if type(request["limit"]) is not int or request["limit"] != _PAGE_SIZE:
        raise ValueError
    requested_activation = _timestamp(request["active_since"])

    from app.modules.analytics.operator_notice_feed import (
        OperatorNoticeCursor,
        OperatorNoticePage,
        read_operator_notice_page,
    )

    cursor = None
    if (wire_cursor := request["cursor"]) is not None:
        if not isinstance(wire_cursor, dict) or wire_cursor.keys() != {*_CURSOR_TIMES, "after_code", "after_kind"}:
            raise ValueError
        parsed = {**wire_cursor, **{field: _timestamp(wire_cursor[field]) for field in _CURSOR_TIMES}}
        cursor = OperatorNoticeCursor.model_validate(parsed, strict=True)
        if cursor.active_since != requested_activation:
            raise ValueError

    enabled = os.environ.get(_PREFIX + "ENABLED", "false")
    if enabled == "false":
        return OperatorNoticePage(status="disabled").model_dump_json().encode("utf-8")
    if enabled != "true":
        raise ValueError
    active_since = _timestamp(os.environ[_PREFIX + "ACTIVE_SINCE"])
    if requested_activation != active_since:
        raise ValueError

    # No application/dotenv DSN, passwords, TCP route, client-selected credentials, or SQL.
    socket = os.environ[_PREFIX + "DB_SOCKET"]
    database = os.environ[_PREFIX + "DB_NAME"]
    if not Path(socket).is_absolute() or not re.fullmatch(r"[a-z_][a-z0-9_]{0,62}", database):
        raise ValueError

    from sqlalchemy import URL
    from sqlalchemy.ext.asyncio import create_async_engine
    from sqlalchemy.pool import NullPool

    engine = create_async_engine(
        URL.create("postgresql+asyncpg", username=_DB_ROLE, database=database),
        connect_args={
            "host": [socket],  # No comma-delimited fallback hosts.
            "port": 5432,
            "timeout": 2,
            "ssl": False,  # Unix socket; use peer authentication on the server.
            "passfile": os.devnull,
            "server_settings": {"search_path": "pg_catalog", "default_transaction_read_only": "on"},
        },
        poolclass=NullPool,
        hide_parameters=True,
    )
    try:
        page = await read_operator_notice_page(engine, active_since=active_since, cursor=cursor, enabled=True)
        return page.model_dump_json().encode("utf-8")
    finally:
        await engine.dispose()


def _deadline(_signum: int, _frame: FrameType | None) -> Never:
    # Do not wait for asyncio cancellation/teardown or try to flush partial output.
    os._exit(2)


def _main() -> int:
    # This one-shot protocol has no diagnostic channel, including dependency warnings.
    with open(os.devnull, "wb") as sink:
        os.dup2(sink.fileno(), 2)
    signal.signal(signal.SIGALRM, _deadline)
    signal.setitimer(signal.ITIMER_REAL, _DEADLINE_SECONDS)
    try:
        if len(sys.argv) != 1 or os.getenv("SSH_ORIGINAL_COMMAND"):
            return 2
        output = asyncio.run(_page(sys.stdin.buffer.read(_REQUEST_BYTES + 1)))
        if len(output) > _REPLY_BYTES:
            return 2
        sys.stdout.buffer.write(output)
        sys.stdout.buffer.flush()
        return 0
    except Exception:
        # Never expose configuration, driver diagnostics, row values, or input.
        return 2


if __name__ == "__main__":
    raise SystemExit(_main())
