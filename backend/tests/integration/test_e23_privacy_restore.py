"""Real CLI and pg_dump/pg_restore on two dedicated socket-only release databases."""

import json
import os
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

import pytest
from scripts.e23_privacy import checkpoint, initialize

pytestmark = pytest.mark.skipif(
    os.getenv("E23_DISPOSABLE_TEST_DATABASES") != "1" or not os.getenv("E23_RESTORE_TEST_SOCKET"),
    reason="requires the dedicated E23 release socket and restore databases",
)

SOURCE = "e23_retention_source"
RESTORED = "e23_retention_restore"
OWNER = "00000000-0000-4000-8000-000000000011"
BYSTANDER = "00000000-0000-4000-8000-000000000022"
OPERATOR = "e23_restore_operator"
ORDINARY = "e23_restore_ordinary"


def run(*args: str, env: dict[str, str], stdin: str | None = None, sqlstate: str | None = None) -> str:
    result = subprocess.run(  # noqa: S603 -- fixed local binaries, explicit disposable databases
        args, env=env, input=stdin, capture_output=True, text=True, check=False, timeout=90
    )
    if sqlstate is not None:
        assert result.returncode != 0 and sqlstate in result.stderr, result.stderr[-4000:]
    else:
        assert result.returncode == 0, result.stderr[-4000:]
    return result.stdout.strip()


def test_real_backup_replays_post_snapshot_erasures_without_touching_accounts(tmp_path: Path) -> None:
    socket = Path(os.environ["E23_RESTORE_TEST_SOCKET"])
    assert socket.is_dir() and socket.name.startswith("e23-release.")
    assert socket.stat().st_uid == os.geteuid() and socket.stat().st_mode & 0o077 == 0
    assert (socket / ".s.PGSQL.5432").is_socket()
    env = {key: val for key, val in os.environ.items() if not key.startswith("PG")}
    env.update(PGHOST=str(socket), PGPORT="5432", PGUSER="e23_ci", PGCONNECT_TIMEOUT="5")

    def dsn(db: str, role: str = "e23_ci") -> str:
        return f"postgresql://{role}@/{db}?host={quote(str(socket), safe='')}"

    def sql(db: str, statement: str) -> str:
        return run("psql", "-XAt", "-v", "ON_ERROR_STOP=1", "-d", db, "-c", statement, env=env)

    for db in (SOURCE, RESTORED):
        assert sql(db, "SELECT current_database() || ':' || (inet_server_addr() IS NULL)") == f"{db}:true"
        assert sql(db, "SELECT count(*) FROM pg_tables WHERE schemaname = 'public'") == "0"
    run(
        sys.executable,
        "-m",
        "alembic",
        "upgrade",
        "head",
        env=env | {"DATABASE_URL": dsn(SOURCE).replace(":", "+asyncpg:", 1)},
    )
    sql(
        SOURCE,
        """
        CREATE ROLE e23_restore_operator LOGIN NOSUPERUSER;
        CREATE ROLE e23_restore_ordinary LOGIN NOSUPERUSER;
        GRANT USAGE ON SCHEMA public TO e23_restore_operator, e23_restore_ordinary;
        GRANT EXECUTE ON FUNCTION public.e23_expire_analytics(), public.e23_erase_analytics(uuid)
            TO e23_restore_operator;
        INSERT INTO users (id, email, name, hashed_password, is_active, is_verified, is_superuser)
        VALUES ('00000000-0000-4000-8000-000000000011', 'erase@example.invalid', '', '!', true, false, false),
               ('00000000-0000-4000-8000-000000000022', 'retain@example.invalid', '', '!', true, false, false);
        INSERT INTO business_events
            (id, schema_version, event_type, semantic_key, entity_id, occurred_at, mode, details)
        SELECT gen_random_uuid(), 1, 'registration_completed', 'synthetic:' || id, id,
               clock_timestamp(), 'unknown', '{"registration_method":"email"}'::jsonb FROM users;
        INSERT INTO business_events
            (id, schema_version, event_type, semantic_key, entity_id, occurred_at, mode, details)
        VALUES (gen_random_uuid(), 1, 'account_verified', 'synthetic:expired',
                '00000000-0000-4000-8000-000000000022', now() - interval '91 days', 'unknown', '{}');
        INSERT INTO business_event_outbox (id, event_id, destination, status, attempts, next_attempt_at)
        SELECT gen_random_uuid(), id, 'internal_projection', 'pending', 0, clock_timestamp() FROM business_events;
        INSERT INTO person_profiles (id, user_id, name, birth_date, birth_place, latitude, longitude, timezone)
        SELECT gen_random_uuid(), id, 'Fixture', DATE '1990-01-01', 'Moscow', 55.75, 37.61, 'Europe/Moscow'
        FROM users WHERE email = 'erase@example.invalid';
        INSERT INTO reports (id, user_id, profile_id, product, status, report_data)
        SELECT gen_random_uuid(), user_id, id, 'self', 'ready', '{"synthetic":true}' FROM person_profiles;
        INSERT INTO payments (id, user_id, amount, provider)
        SELECT gen_random_uuid(), user_id, 100, 'test' FROM person_profiles;
        INSERT INTO entitlements (id, user_id, product, source_payment_id, starts_at)
        SELECT gen_random_uuid(), user_id, 'self', id, now() FROM payments;
        """,
    )
    product_snapshot = """
        SELECT (SELECT row_to_json(p) FROM payments p), (SELECT row_to_json(r) FROM reports r),
               (SELECT row_to_json(e) FROM entitlements e)
    """
    baseline = sql(SOURCE, product_snapshot)
    assert len(baseline.split("|")) == 3 and all(baseline.split("|"))
    journal = tmp_path / "erasures.sqlite3"
    stream = initialize(journal)
    dump = tmp_path / "synthetic.dump"
    dump.touch(mode=0o600)
    run("pg_dump", "-Fc", "-f", str(dump), SOURCE, env=env)
    cli = (sys.executable, "-m", "scripts.e23_privacy")
    erased = run(
        *cli,
        "erase",
        "--journal",
        str(journal),
        "--expect-database",
        SOURCE,
        "--apply",
        env=env | {"E23_PRIVACY_DATABASE_URL": dsn(SOURCE, OPERATOR)},
        stdin=OWNER + "\n",
    )
    assert json.loads(erased)["business_events"] == 1
    assert OWNER not in erased
    assert sql(SOURCE, "SELECT DISTINCT entity_id FROM business_events") == BYSTANDER
    assert sql(SOURCE, product_snapshot) == baseline
    assert checkpoint(journal) == (stream, 1)
    run("pg_restore", "--exit-on-error", "-d", RESTORED, str(dump), env=env)
    analytics_counts = "SELECT (SELECT count(*) FROM business_events), (SELECT count(*) FROM business_event_outbox)"
    assert sql(RESTORED, analytics_counts) == "3|3"
    denied_queries = ("SELECT public.e23_expire_analytics()", "SELECT public.e23_erase_analytics(NULL::uuid)")
    for query in denied_queries:
        run(
            "psql",
            "-XAt",
            "-v",
            "ON_ERROR_STOP=1",
            "-v",
            "VERBOSITY=sqlstate",
            "-d",
            RESTORED,
            "-c",
            query,
            env=env | {"PGUSER": ORDINARY},
            sqlstate="42501",
        )
    assert sql(RESTORED, analytics_counts) == "3|3"
    assert sql(RESTORED, "SELECT has_table_privilege('e23_restore_operator', 'users', 'SELECT')") == "f"
    args = (
        *cli,
        "replay",
        "--journal",
        str(journal),
        "--expect-database",
        RESTORED,
        "--stream",
        str(stream),
        "--through",
        "1",
        "--apply",
    )
    for expected_deleted in (2, 0):
        output = run(*args, env=env | {"E23_PRIVACY_DATABASE_URL": dsn(RESTORED, OPERATOR)})
        assert json.loads(output)["business_events"] == expected_deleted
        assert sql(RESTORED, analytics_counts) == "1|1"
        assert sql(RESTORED, "SELECT entity_id FROM business_events") == BYSTANDER
        assert sql(RESTORED, "SELECT count(*) FROM users") == "2"
        assert sql(RESTORED, product_snapshot) == baseline
