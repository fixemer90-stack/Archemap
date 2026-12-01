"""Runs inside the disposable reader container, not on the Docker host."""

import asyncio
import json
import os
import pwd
import shutil
import socket
import stat
import subprocess
import sys
import time
from datetime import timedelta
from pathlib import Path

import asyncpg  # type: ignore[import-untyped]

from app.modules.analytics.operator_notice_feed import OperatorNoticePage

ROLE = "archemap_hermes_notice"
DB = "notice_rehearsal"
SOCKET = "/notice-socket"
LAUNCH = "/rehearsal/reader-launch"
MODULE = [sys.executable, "-I", "-m", "app.modules.analytics.hermes_notice_feed_reader"]
ALLOWED = {"created_at", "code", "kind"}
CONTROL = Path("/run/control/activation")


def call(command: list[str], cursor: object = None) -> subprocess.CompletedProcess[bytes]:
    request = json.dumps({"active_since": CONTROL.read_text().strip(), "limit": 50, "cursor": cursor})
    # Callers provide only the fixed launcher or isolated module argv.
    return subprocess.run(command, input=request.encode(), capture_output=True, timeout=5, env={}, check=False)  # noqa: S603


def pages() -> None:
    assert os.getuid() == os.getgid() == 47023 and pwd.getpwuid(os.getuid()).pw_name == "notice_reader"
    assert os.getgroups() == [47023]
    assert shutil.which("docker") is None and shutil.which("sudo") is None
    for path in (
        "/var/run/docker.sock",
        "/var/lib/postgresql/data",
        "/usr/local/lib/python3.12/site-packages/app/config.py",
    ):
        assert not Path(path).exists(), path
    assert os.statvfs(SOCKET).f_flag & os.ST_RDONLY
    assert os.stat(SOCKET).st_gid == 47023 and stat.S_IMODE(os.stat(SOCKET).st_mode) == 0o750
    sock = os.stat(f"{SOCKET}/.s.PGSQL.5432")
    assert stat.S_ISSOCK(sock.st_mode) and sock.st_gid == 47023 and stat.S_IMODE(sock.st_mode) == 0o770
    assert not os.access(LAUNCH, os.W_OK) and not os.access(CONTROL, os.W_OK)
    first = call([LAUNCH])
    assert first.returncode == 0 and not first.stderr
    p1 = OperatorNoticePage.model_validate_json(first.stdout)
    assert p1.status == "ok" and p1.next_cursor and len(p1.notices) == 50
    second = call([LAUNCH], p1.next_cursor.model_dump(mode="json"))
    assert second.returncode == 0 and not second.stderr
    p2 = OperatorNoticePage.model_validate_json(second.stdout)
    assert p2.status == "ok" and p2.next_cursor is None and len(p2.notices) == 2
    notices = p1.notices + p2.notices
    assert len({n.notice_id for n in notices}) == 52
    assert [n.created_at for n in notices] == sorted(n.created_at for n in notices)
    assert all(n.code == "projection_backlog" and n.expires_at - n.created_at == timedelta(hours=24) for n in notices)
    assert {n.kind for n in notices} == {"opened", "resolved"}
    disabled = call(MODULE)
    assert disabled.returncode == 0 and not disabled.stderr
    assert OperatorNoticePage.model_validate_json(disabled.stdout) == OperatorNoticePage(status="disabled")
    print("PASS reader UID:GID 47023:47023; read-only socket mount; typed pages 50+2; default off")


async def connect(host: str = SOCKET, user: str = ROLE, database: str = DB) -> asyncpg.Connection:
    return await asyncpg.connect(host=host, user=user, database=database, ssl=False, timeout=2, passfile=os.devnull)


async def refuse(**kwargs: str) -> None:
    try:
        conn = await connect(**kwargs)
    except asyncpg.InvalidAuthorizationSpecificationError:
        return
    await conn.close()
    raise AssertionError(f"unexpected authentication: {kwargs}")


async def permissions(*, full_schema: bool = False) -> None:
    conn = await connect()
    try:
        identity = await conn.fetchrow("SELECT session_user, current_user, current_database(), inet_client_addr()")
        assert tuple(identity) == (ROLE, ROLE, DB, None)
        assert await conn.fetchval("SHOW transaction_read_only") == "on"
        attrs = await conn.fetchrow("""
            SELECT rolcanlogin, rolinherit, rolsuper, rolcreatedb, rolcreaterole, rolreplication, rolbypassrls
            FROM pg_roles WHERE rolname = current_user
        """)
        assert tuple(attrs) == (True, False, False, False, False, False, False)
        assert not await conn.fetchval(
            "SELECT EXISTS (SELECT 1 FROM pg_auth_members WHERE member = current_user::regrole)"
        )
        for privilege in ("CONNECT", "TEMP", "CREATE"):
            assert await conn.fetchval("SELECT has_database_privilege(current_database(), $1)", privilege) == (
                privilege == "CONNECT"
            )
        assert await conn.fetchval("SELECT has_schema_privilege('public', 'USAGE')")
        assert not await conn.fetchval("SELECT has_schema_privilege('public', 'CREATE')")
        assert not await conn.fetchval("SELECT has_table_privilege('public.business_operator_messages', 'SELECT')")
        columns = await conn.fetch("""
            SELECT attname FROM pg_attribute WHERE attrelid = 'public.business_operator_messages'::regclass
            AND attnum > 0 AND has_column_privilege(attrelid, attnum, 'SELECT')
        """)
        assert {r[0] for r in columns} == ALLOWED
        assert await conn.fetchval("SELECT count(created_at) FROM public.business_operator_messages") == 56
        # Bypass the default read-only *setting* to prove real privilege denials, not SQLSTATE 25006.
        await conn.execute("SET default_transaction_read_only = off")
        assert await conn.fetchval("SHOW transaction_read_only") == "off"
        unrelated_queries = (
            (
                "SELECT email FROM public.users",
                "SELECT * FROM public.business_event_outbox",
                "SELECT public.reject_business_event_mutation()",
                "SET ROLE notice_rehearsal_app",
            )
            if full_schema
            else ("SELECT secret FROM public.unrelated_private_table", "SELECT public.private_fn()")
        )
        denied_queries = (
            "SELECT message_key FROM public.business_operator_messages",
            "SELECT payload FROM public.business_operator_messages",
            "SELECT * FROM public.business_operator_messages",
            *unrelated_queries,
            "SELECT pg_read_file('PG_VERSION')",
            "INSERT INTO public.business_operator_messages VALUES ('x','x','opened',now(),'{}')",
            "UPDATE public.business_operator_messages SET kind='resolved'",
            "DELETE FROM public.business_operator_messages",
            "TRUNCATE public.business_operator_messages",
            "ALTER TABLE public.business_operator_messages ADD COLUMN probe integer",
            "CREATE TABLE public.probe (id int)",
            "CREATE TEMP TABLE probe (id int)",
            "CREATE SCHEMA probe",
            "SET ROLE postgres",
        )
        for query in denied_queries:
            txn = conn.transaction()
            await txn.start()
            try:
                await conn.execute(query)
            except asyncpg.InsufficientPrivilegeError:
                pass
            else:
                raise AssertionError(f"expected 42501: {query}")
            finally:
                await txn.rollback()
        if full_schema:
            # Only the app-schema policy is certified. PostgreSQL's stock system functions
            # are a separate surface. Demonstrate this without committing a large object.
            txn = conn.transaction()
            await txn.start()
            try:
                assert await conn.fetchval("SELECT pg_catalog.lo_create(0)") > 0
            finally:
                await txn.rollback()
            print("LIMIT stock pg_catalog.lo_create remains usable with read-only off (rolled back)")
    finally:
        await conn.close()
    await refuse(database="postgres")
    await refuse(user="postgres")
    if full_schema:
        await refuse(database="template0")
        await refuse(database="template1")
        await refuse(user="notice_rehearsal_app")
    print(
        f"PASS effective column ACL; {len(denied_queries)} SQLSTATE 42501 denials; "
        "alternate databases and roles rejected"
    )


if __name__ == "__main__":
    match sys.argv[1]:
        case "pages":
            pages()
        case "permissions":
            asyncio.run(permissions())
        case "full-permissions":
            asyncio.run(permissions(full_schema=True))
        case "wrong-uid":
            assert os.getuid() == 47024 and os.getgid() == 47023 and os.access(SOCKET, os.X_OK)
            asyncio.run(refuse())
            print("PASS different UID with socket group denied by PostgreSQL peer authentication")
        case "outside-group":
            assert os.getuid() == os.getgid() == 47024 and not os.access(SOCKET, os.X_OK)
            with socket.socket(socket.AF_UNIX) as client:
                try:
                    client.connect(f"{SOCKET}/.s.PGSQL.5432")
                except PermissionError:
                    pass
                else:
                    raise AssertionError("socket reachable outside the dedicated group")
            print("PASS a process outside the socket group cannot reach the socket inode")
        case "outage":
            start = time.monotonic()
            result = call([LAUNCH])
            assert result.returncode == 2 and not result.stdout and not result.stderr
            assert time.monotonic() - start < 4.5
            print("PASS DB-down reader exited 2 silently within 4.5s")
        case _:
            raise SystemExit("unknown probe")
