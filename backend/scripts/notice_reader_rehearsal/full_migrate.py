"""Inside the network-disabled migration container; never start an app or worker."""

import asyncio
import os
import sys

import asyncpg  # type: ignore[import-untyped]
from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

APP = "notice_rehearsal_app"
READER = "archemap_hermes_notice"
DB = "notice_rehearsal"
SOCKET = "/notice-socket"


async def connect() -> asyncpg.Connection:
    conn = await asyncpg.connect(host=SOCKET, user=APP, database=DB, ssl=False, timeout=2, passfile=os.devnull)
    identity = await conn.fetchrow("SELECT session_user, current_user, current_database(), inet_client_addr()")
    assert tuple(identity) == (APP, APP, DB, None)
    return conn


async def pristine() -> None:
    conn = await connect()
    try:
        assert await conn.fetchval("SELECT current_schemas(false) = ARRAY['public']::name[]")
        assert not await conn.fetchval("""
            SELECT EXISTS (SELECT FROM pg_namespace WHERE nspname NOT IN
                ('pg_catalog', 'pg_toast', 'information_schema', 'public'))
                OR EXISTS (SELECT FROM pg_class WHERE relnamespace = 'public'::regnamespace)
                OR EXISTS (SELECT FROM pg_proc WHERE pronamespace = 'public'::regnamespace)
                OR EXISTS (SELECT FROM pg_type WHERE typnamespace = 'public'::regnamespace)
        """)
    finally:
        await conn.close()


async def app_check() -> None:
    conn = await connect()
    try:
        txn = conn.transaction()
        await txn.start()
        try:
            await conn.execute("CREATE TEMP TABLE e23_app_temp (value integer)")
            assert await conn.execute("INSERT INTO e23_app_temp VALUES (1)") == "INSERT 0 1"
            await conn.execute("CREATE FUNCTION public.e23_app_fn() RETURNS integer LANGUAGE sql AS 'SELECT 7'")
            assert await conn.fetchval("SELECT public.e23_app_fn()") == 7
            assert not await conn.fetchval(
                "SELECT has_function_privilege($1, 'public.e23_app_fn()', 'EXECUTE')", READER
            )
            assert (
                await conn.execute("""
                INSERT INTO public.business_operator_messages VALUES ('app-smoke', 'projection_backlog', 'opened',
                    now(), '{"synthetic":true}')
            """)
                == "INSERT 0 1"
            )
            assert (
                await conn.fetchval("""
                SELECT payload->>'synthetic' FROM public.business_operator_messages WHERE message_key='app-smoke'
            """)
                == "true"
            )
            assert (
                await conn.execute("""
                UPDATE public.business_operator_messages SET kind='resolved' WHERE message_key='app-smoke'
            """)
                == "UPDATE 1"
            )
            deleted = await conn.execute("DELETE FROM public.business_operator_messages WHERE message_key='app-smoke'")
            assert deleted == "DELETE 1"
        finally:
            await txn.rollback()
    finally:
        await conn.close()
    print("PASS app peer login: TEMP, schema DDL, own routine EXECUTE, notice read/write; future routine not PUBLIC")


if __name__ == "__main__":
    if sys.argv[1:] == ["app-check"]:
        asyncio.run(app_check())
    elif sys.argv[1:] == ["migrate"]:
        asyncio.run(pristine())
        os.environ["DATABASE_URL"] = f"postgresql+asyncpg://{APP}@/{DB}?host={SOCKET}"
        os.environ["APP_ENV"] = "development"
        config = Config("alembic.ini")
        head = ScriptDirectory.from_config(config).get_current_head()
        assert head is not None
        command.upgrade(config, "head")
        print(head)  # Caller compares this against live public.alembic_version.
    else:
        raise SystemExit("unknown migration operation")
