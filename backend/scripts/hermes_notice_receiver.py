"""One-shot, offline-testable E23 receiver for the Hermes host (POSIX, stdlib only)."""

import argparse
import fcntl
import json
import os
import re
import selectors
import signal
import sqlite3
import stat
import subprocess
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from enum import Enum
from hashlib import sha256
from pathlib import Path
from typing import Never, Protocol

PAGE_SIZE = 50
MAX_PAGES = 20
MAX_AGE = timedelta(hours=24)
CURSOR_TTL = timedelta(minutes=5)
READER_BYTES = 32 * 1024
RECEIPT_BYTES = 256
READER_TIMEOUT = 5.0
SEND_TIMEOUT = 3.0
STATE_VERSION = 1
TIME_FORMAT = re.compile(
    r"[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}:[0-9]{2}(?:\.[0-9]{1,6})?"
    r"(?:Z|[+-](?:[01][0-9]|2[0-3]):[0-5][0-9])"
)

TEMPLATES = {
    ("career_provider_degraded", "opened"): "Astrotype monitoring: Career provider degradation opened.",
    ("career_provider_degraded", "resolved"): "Astrotype monitoring: Career provider degradation resolved.",
    ("projection_backlog", "opened"): "Astrotype monitoring: projection backlog opened.",
    ("projection_backlog", "resolved"): "Astrotype monitoring: projection backlog resolved.",
    ("projector_stale", "opened"): "Astrotype monitoring: projector stale opened.",
    ("projector_stale", "resolved"): "Astrotype monitoring: projector stale resolved.",
}

NoticeKey = tuple[datetime, str, str]


class UnavailableError(Exception):
    """Invalid or unavailable local prerequisites/feed; details must not be logged."""


class BusyError(Exception):
    """Another poll holds the state lock."""


class DeliveryOutcome(Enum):
    ACKNOWLEDGED = "acknowledged"
    INDETERMINATE = "indeterminate"


class DeliveryTransport(Protocol):
    def send(self, message: str) -> DeliveryOutcome:
        """Perform at most one direct send; return only a bounded typed outcome."""
        ...


@dataclass(frozen=True)
class Notice:
    notice_id: str
    key: NoticeKey
    expires_at: datetime


@dataclass(frozen=True)
class Cursor:
    active_since: datetime
    through: datetime
    expires_at: datetime
    after: NoticeKey

    def as_json(self) -> dict[str, str]:
        return {
            "active_since": self.active_since.isoformat(),
            "through": self.through.isoformat(),
            "expires_at": self.expires_at.isoformat(),
            "after_created_at": self.after[0].isoformat(),
            "after_code": self.after[1],
            "after_kind": self.after[2],
        }


class FeedReader(Protocol):
    def read(self, active_since: datetime, cursor: Cursor | None) -> bytes:
        """Return the bounded serialized OperatorNoticePage for the requested scope."""
        ...


def _object_pairs(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise UnavailableError
        result[key] = value
    return result


def _reject_constant(_value: str) -> object:
    raise UnavailableError


def _json(raw: bytes, limit: int) -> object:
    if len(raw) > limit:
        raise UnavailableError
    try:
        return json.loads(raw.decode("utf-8"), object_pairs_hook=_object_pairs, parse_constant=_reject_constant)
    except (ValueError, RecursionError):
        raise UnavailableError from None


def _fields(value: object, *fields: str) -> dict[str, object]:
    if not isinstance(value, dict) or value.keys() != set(fields):
        raise UnavailableError
    return value


def _timestamp(value: object) -> datetime:
    if not isinstance(value, str) or not TIME_FORMAT.fullmatch(value):
        raise UnavailableError
    try:
        return datetime.fromisoformat(value).astimezone(UTC)
    except (ValueError, OverflowError):
        raise UnavailableError from None


def _key(created: object, code: object, kind: object) -> NoticeKey:
    if not isinstance(code, str) or not isinstance(kind, str) or (code, kind) not in TEMPLATES:
        raise UnavailableError
    return _timestamp(created), code, kind


def _notice(value: object) -> Notice:
    fields = _fields(value, "notice_id", "code", "kind", "created_at", "expires_at")
    created, code, kind = _key(fields["created_at"], fields["code"], fields["kind"])
    expires = _timestamp(fields["expires_at"])
    identity = f"astrotype/operator-notice/v1:{code}:{kind}:{created.isoformat()}"
    notice_id = sha256(identity.encode("ascii")).hexdigest()
    if fields["notice_id"] != notice_id or expires != created + MAX_AGE:
        raise UnavailableError
    return Notice(notice_id, (created, code, kind), expires)


def _cursor(value: object) -> Cursor:
    fields = _fields(value, "active_since", "through", "expires_at", "after_created_at", "after_code", "after_kind")
    return Cursor(
        _timestamp(fields["active_since"]),
        _timestamp(fields["through"]),
        _timestamp(fields["expires_at"]),
        _key(fields["after_created_at"], fields["after_code"], fields["after_kind"]),
    )


def _read_window(reader: FeedReader, active_since: datetime) -> list[Notice] | None:
    cursor: Cursor | None = None
    notices: list[Notice] = []
    for _ in range(MAX_PAGES):
        if cursor is not None and datetime.now(UTC) >= cursor.expires_at:
            raise UnavailableError
        page = _fields(_json(reader.read(active_since, cursor), READER_BYTES), "status", "notices", "next_cursor")
        now = datetime.now(UTC)
        rows = page["notices"]
        if not isinstance(rows, list) or len(rows) > PAGE_SIZE:
            raise UnavailableError
        if page["status"] == "disabled" and not rows and page["next_cursor"] is None:
            return None
        if page["status"] != "ok" or (cursor is not None and now >= cursor.expires_at):
            raise UnavailableError
        next_cursor = _cursor(page["next_cursor"]) if page["next_cursor"] is not None else None
        through = cursor.through if cursor else next_cursor.through if next_cursor else now
        if through > now:
            raise UnavailableError
        after = cursor.after if cursor else None
        for raw in rows:
            notice = _notice(raw)
            if not active_since < notice.key[0] <= through or (after is not None and notice.key <= after):
                raise UnavailableError
            notices.append(notice)
            after = notice.key
        if next_cursor is None:
            return notices
        if (
            len(rows) != PAGE_SIZE
            or next_cursor.active_since != active_since
            or next_cursor.through != through
            or next_cursor.expires_at != through + CURSOR_TTL
            or now >= next_cursor.expires_at
            or next_cursor.after != after
            or not max(active_since, through - MAX_AGE) < next_cursor.after[0] <= through
        ):
            raise UnavailableError
        cursor = next_cursor
    raise UnavailableError  # Never dispatch from a truncated or inconsistent window.


def _local_adapter(executable: Path, request: bytes, limit: int, timeout: float) -> bytes:
    # Requests are smaller than the minimum POSIX PIPE_BUF, so the only write to
    # the fresh pipe cannot block even if the helper doesn't read it.
    if not executable.is_absolute() or len(request) > 512:
        raise UnavailableError
    deadline = time.monotonic() + timeout
    try:
        with subprocess.Popen(  # noqa: S603 - fixed operator-configured executable, never sourced from feed
            [str(executable)],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            env={"PATH": os.defpath, "LANG": "C.UTF-8"},
            start_new_session=True,
        ) as proc:
            complete = False
            try:
                assert proc.stdin is not None and proc.stdout is not None
                proc.stdin.write(request)
                proc.stdin.close()
                output = bytearray()
                with selectors.DefaultSelector() as selector:
                    selector.register(proc.stdout, selectors.EVENT_READ)
                    while True:
                        remaining = deadline - time.monotonic()
                        if remaining <= 0 or not selector.select(remaining):
                            raise UnavailableError
                        chunk = os.read(proc.stdout.fileno(), min(8192, limit - len(output) + 1))
                        if not chunk:
                            break
                        output.extend(chunk)
                        if len(output) > limit:
                            raise UnavailableError
                if proc.wait(timeout=max(0, deadline - time.monotonic())) != 0 or time.monotonic() >= deadline:
                    raise UnavailableError
                complete = True
                return bytes(output)
            finally:
                if not complete:
                    with suppress(ProcessLookupError):
                        os.killpg(proc.pid, signal.SIGKILL)
    except (OSError, subprocess.TimeoutExpired):
        raise UnavailableError from None


@dataclass(frozen=True)
class LocalFeedReader:
    executable: Path

    def read(self, active_since: datetime, cursor: Cursor | None) -> bytes:
        request = {
            "active_since": active_since.isoformat(),
            "limit": PAGE_SIZE,
            "cursor": cursor.as_json() if cursor else None,
        }
        return _local_adapter(self.executable, json.dumps(request).encode("ascii"), READER_BYTES, READER_TIMEOUT)


@dataclass(frozen=True)
class LocalDeliveryTransport:
    executable: Path

    def send(self, message: str) -> DeliveryOutcome:
        try:
            raw = _local_adapter(self.executable, message.encode("ascii"), RECEIPT_BYTES, SEND_TIMEOUT)
            if _json(raw, RECEIPT_BYTES) == {"status": "acknowledged"}:
                return DeliveryOutcome.ACKNOWLEDGED
        except UnavailableError:
            pass
        return DeliveryOutcome.INDETERMINATE


def _private_parent(state: Path) -> None:
    parent = state.parent.stat()
    if parent.st_uid != os.geteuid() or parent.st_mode & 0o077:
        raise UnavailableError


def _initialize(state: Path) -> None:
    _private_parent(state)
    fd = os.open(state, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        os.fchmod(fd, 0o600)
        with closing(sqlite3.connect(state.as_uri() + "?mode=rw", uri=True, timeout=1)) as conn, conn:
            conn.execute("PRAGMA synchronous = EXTRA")
            conn.execute("BEGIN IMMEDIATE")
            conn.execute("""
                CREATE TABLE delivery (
                    notice_id TEXT PRIMARY KEY NOT NULL,
                    status TEXT NOT NULL CHECK (status IN ('indeterminate', 'acknowledged'))
                ) WITHOUT ROWID
            """)
            conn.execute(f"PRAGMA user_version = {STATE_VERSION}")
        parent_fd = os.open(state.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            os.fsync(parent_fd)
        finally:
            os.close(parent_fd)
    finally:
        os.close(fd)


@contextmanager
def _locked_state(state: Path) -> Iterator[sqlite3.Connection]:
    _private_parent(state)
    fd = os.open(state, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    try:
        info = os.fstat(fd)
        if not stat.S_ISREG(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
            raise UnavailableError
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise BusyError from None
        with closing(sqlite3.connect(state.as_uri() + "?mode=rw", uri=True, timeout=1)) as conn:
            if conn.execute("PRAGMA user_version").fetchone() != (STATE_VERSION,):
                raise UnavailableError
            if conn.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise UnavailableError
            conn.execute("PRAGMA synchronous = EXTRA")
            yield conn
    finally:
        os.close(fd)


def poll(state: Path, active_since: datetime, reader: FeedReader, transport: DeliveryTransport) -> str:
    """Validate a complete window and attempt at most one new notice, without replay."""
    with _locked_state(state) as conn:
        notices = _read_window(reader, active_since)
        if notices is None:
            return "disabled"
        for notice in notices:
            if datetime.now(UTC) >= notice.expires_at:
                continue
            with conn:
                claim = conn.execute(
                    "INSERT INTO delivery VALUES (?, 'indeterminate') ON CONFLICT(notice_id) DO NOTHING",
                    (notice.notice_id,),
                )
            if claim.rowcount != 1:
                continue
            # Never reclaim a committed fence, even if expiry passes before dispatch.
            if datetime.now(UTC) >= notice.expires_at:
                return "indeterminate"
            try:
                if transport.send(TEMPLATES[notice.key[1:]]) is not DeliveryOutcome.ACKNOWLEDGED:
                    return "indeterminate"
                with conn:
                    ack = conn.execute(
                        "UPDATE delivery SET status = 'acknowledged' WHERE notice_id = ? AND status = 'indeterminate'",
                        (notice.notice_id,),
                    )
                    if ack.rowcount != 1:
                        raise UnavailableError
            except Exception:
                # Untrusted exception detail is never emitted; the committed claim stays put.
                return "indeterminate"
            return "acknowledged"
        return "idle"


class _Parser(argparse.ArgumentParser):
    def error(self, message: str) -> Never:
        raise UnavailableError


def main() -> int:
    parser = _Parser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    initialize = commands.add_parser("init-state")
    initialize.add_argument("--state", type=Path, required=True)
    runner = commands.add_parser("poll")
    runner.add_argument("--state", type=Path, required=True)
    runner.add_argument("--active-since", required=True)
    runner.add_argument("--reader", type=Path, required=True)
    runner.add_argument("--sender", type=Path, required=True)
    try:
        args = parser.parse_args()
        if not args.state.is_absolute():
            raise UnavailableError
        if args.command == "init-state":
            _initialize(args.state)
            result = "initialized"
        else:
            if not args.reader.is_absolute() or not args.sender.is_absolute():
                raise UnavailableError
            result = poll(
                args.state,
                _timestamp(args.active_since),
                LocalFeedReader(args.reader),
                LocalDeliveryTransport(args.sender),
            )
    except BusyError:
        result = "busy"
    except (UnavailableError, OSError, OverflowError, ValueError, sqlite3.Error):
        result = "unavailable"
    print(f"hermes_notice_receiver={result}")
    return {
        "initialized": 0,
        "acknowledged": 0,
        "idle": 0,
        "indeterminate": 1,
        "unavailable": 2,
        "busy": 3,
        "disabled": 4,
    }[result]


if __name__ == "__main__":
    raise SystemExit(main())
