"""Operator-only E23 retention and restore replay; no application settings fallback."""

import argparse
import asyncio
import fcntl
import json
import os
import re
import sqlite3
import stat
import sys
from collections import Counter
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from datetime import UTC, datetime, timedelta
from functools import partial
from pathlib import Path
from typing import Protocol
from uuid import UUID, uuid4

from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine
from sqlalchemy.pool import NullPool


class Apply(Protocol):
    async def __call__(self, ids: tuple[UUID, ...], *, expire: bool) -> dict[str, int]: ...


def _require_private(info: os.stat_result, *, directory: bool) -> None:
    expected = stat.S_ISDIR if directory else stat.S_ISREG
    if not expected(info.st_mode) or info.st_uid != os.geteuid() or info.st_mode & 0o077:
        raise ValueError("operator paths must be private, owned and not symlinks")
    if not directory and info.st_nlink != 1:
        raise ValueError("operator files must not be hard-linked")


def _private(path: Path, *, directory: bool) -> None:
    try:
        info = path.lstat()
    except OSError as exc:
        raise ValueError("private operator path missing or unreadable") from exc
    _require_private(info, directory=directory)


@contextmanager
def _directory_lock(path: Path) -> Iterator[int]:
    descriptor = os.open(path, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
    try:
        _require_private(os.fstat(descriptor), directory=True)
        fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        yield descriptor
    finally:
        os.close(descriptor)


def prune_backups(path: Path, *, now: datetime, apply: bool = False) -> int:
    """Only manage complete, trusted exports staged into the exact private spool."""
    if now.utcoffset() is None:
        raise ValueError("backup clock must be timezone aware")
    deadline = now.astimezone(UTC) - timedelta(days=30)
    with _directory_lock(path) as descriptor:
        expired = []
        for entry in sorted(os.listdir(descriptor)):
            match = re.fullmatch(r"e23-([0-9]{8}T[0-9]{6}Z)\.dump", entry)
            if not match:
                raise ValueError("unexpected entry in the managed backup spool")
            _require_private(os.stat(entry, dir_fd=descriptor, follow_symlinks=False), directory=False)
            created = datetime.strptime(match[1], "%Y%m%dT%H%M%SZ").replace(tzinfo=UTC)
            if created > now:
                raise ValueError("backup timestamp is in the future")
            if created <= deadline:
                expired.append(entry)
        if apply:
            for entry in expired:
                os.unlink(entry, dir_fd=descriptor)
            os.fsync(descriptor)
        return len(expired)


@contextmanager
def _open(path: Path) -> Iterator[sqlite3.Connection]:
    _private(path.parent, directory=True)
    _private(path, directory=False)
    conn = sqlite3.connect(f"{path.absolute().as_uri()}?mode=rw", uri=True, isolation_level=None)
    try:
        conn.execute("PRAGMA synchronous=FULL")
        conn.execute("BEGIN IMMEDIATE")
        yield conn
        conn.commit()
    finally:
        conn.close()


def initialize(path: Path) -> UUID:
    _private(path.parent, directory=True)
    descriptor = os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY | os.O_NOFOLLOW, 0o600)
    os.close(descriptor)
    stream = uuid4()
    with _open(path) as conn:
        conn.execute("CREATE TABLE stream (id TEXT PRIMARY KEY NOT NULL)")
        conn.execute("INSERT INTO stream VALUES (?)", (str(stream),))
        conn.execute("CREATE TABLE erasures (seq INTEGER PRIMARY KEY, owner TEXT UNIQUE NOT NULL)")
    descriptor = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    return stream


def _stream(conn: sqlite3.Connection) -> UUID:
    rows = conn.execute("SELECT id FROM stream").fetchall()
    if len(rows) != 1:
        raise ValueError("invalid journal stream")
    return _uuid(rows[0][0])


def _uuid(value: str) -> UUID:
    parsed = UUID(value)
    if str(parsed) != value:
        raise ValueError("noncanonical identifier")
    return parsed


def _entries(conn: sqlite3.Connection) -> tuple[UUID, ...]:
    rows = conn.execute("SELECT seq, owner FROM erasures ORDER BY seq").fetchall()
    if any(actual != expected for expected, (actual, _) in enumerate(rows, start=1)):
        raise ValueError("journal sequence has a gap")
    return tuple(_uuid(owner) for _, owner in rows)


def checkpoint(path: Path) -> tuple[UUID, int]:
    with _open(path) as conn:
        return _stream(conn), len(_entries(conn))


def snapshot(path: Path, *, stream: UUID, through: int) -> tuple[UUID, ...]:
    with _open(path) as conn:
        if _stream(conn) != stream:
            raise ValueError("journal stream mismatch")
        entries = _entries(conn)
        if through != len(entries):
            raise ValueError("journal checkpoint mismatch")
        return entries


async def erase(path: Path, owner: UUID, apply: Apply) -> dict[str, int]:
    # Commit the independent erasure intent before touching the possibly restored DB.
    with _directory_lock(path.parent):
        with _open(path) as conn:
            _stream(conn)
            _entries(conn)
            conn.execute("INSERT INTO erasures (owner) VALUES (?) ON CONFLICT(owner) DO NOTHING", (str(owner),))
        return await apply((owner,), expire=False)


async def replay(path: Path, stream: UUID, through: int, apply: Apply) -> dict[str, int]:
    with _directory_lock(path.parent):
        return await apply(snapshot(path, stream=stream, through=through), expire=True)


@asynccontextmanager
async def _connection(database: str) -> AsyncIterator[AsyncConnection]:
    dsn = os.environ.get("E23_PRIVACY_DATABASE_URL", "")
    if not dsn.startswith(("postgresql://", "postgres://")):
        raise ValueError("explicit E23_PRIVACY_DATABASE_URL required")
    url = make_url(dsn).set(drivername="postgresql+asyncpg")
    engine = create_async_engine(url, poolclass=NullPool, connect_args={"timeout": 5, "command_timeout": 35})
    try:
        async with engine.begin() as conn:
            if await conn.scalar(text("SELECT pg_catalog.current_database()")) != database:
                raise ValueError("unexpected database")
            yield conn
    finally:
        await engine.dispose()


def _counts(result: object) -> dict[str, int]:
    if not isinstance(result, dict) or any(
        not re.fullmatch(r"[a-z_]{1,48}", key) or type(count) is not int or count < 0 for key, count in result.items()
    ):
        raise ValueError("unexpected retention counters")
    return {str(key): int(count) for key, count in result.items()}


async def apply_db(database: str, ids: tuple[UUID, ...], *, expire: bool) -> dict[str, int]:
    totals: Counter[str] = Counter()
    async with _connection(database) as conn:
        await conn.execute(text("SET LOCAL lock_timeout = '5s'"))
        await conn.execute(text("SET LOCAL statement_timeout = '30s'"))
        for owner in ids:
            counts = await conn.scalar(
                text("SELECT public.e23_erase_analytics(CAST(:owner AS uuid))"), {"owner": owner}
            )
            totals.update(_counts(counts))
        if expire:
            totals.update(_counts(await conn.scalar(text("SELECT public.e23_expire_analytics()"))))
    return dict(totals)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_subparsers(dest="operation", required=True)
    prune = modes.add_parser("prune-backups")
    prune.add_argument("--directory", type=Path, required=True)
    prune.add_argument("--apply", action="store_true")
    for name in ("init-journal", "checkpoint", "erase", "replay", "expire"):
        mode = modes.add_parser(name)
        if name != "expire":
            mode.add_argument("--journal", type=Path, required=True)
        if name in {"erase", "replay", "expire"}:
            mode.add_argument("--expect-database", required=True)
            mode.add_argument("--apply", required=True, action="store_true")
        if name == "replay":
            mode.add_argument("--stream", required=True)
            mode.add_argument("--through", required=True, type=int)
    args = parser.parse_args()
    try:
        if args.operation == "prune-backups":
            eligible = prune_backups(args.directory, now=datetime.now(UTC), apply=args.apply)
            print(json.dumps({"expired_backups": eligible, "applied": args.apply}))
            return
        if args.operation == "init-journal":
            initialize(args.journal)
        if args.operation in {"init-journal", "checkpoint"}:
            stream, through = checkpoint(args.journal)
            print(json.dumps({"stream": str(stream), "through": through}))
            return
        apply = partial(apply_db, args.expect_database)
        if args.operation == "erase":
            # Read an approved canonical UUID from private stdin, never argv.
            owner = _uuid(sys.stdin.readline(38).removesuffix("\n"))
            result = asyncio.run(erase(args.journal, owner, apply))
        elif args.operation == "replay":
            result = asyncio.run(replay(args.journal, _uuid(args.stream), args.through, apply))
        else:
            result = asyncio.run(apply((), expire=True))
    except (OSError, TimeoutError, ValueError, RuntimeError, sqlite3.Error, SQLAlchemyError):
        parser.exit(1, "E23 privacy operation failed; keep recording off and reconcile before proceeding.\n")
    print(json.dumps(result, sort_keys=True))


if __name__ == "__main__":
    main()
