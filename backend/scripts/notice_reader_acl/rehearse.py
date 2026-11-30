"""Exercise the actual sealed ACL operator only on the full-schema disposable Docker fixture."""

import argparse
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Any, cast

from scripts.notice_reader_acl.manage import READER, digest, encode
from scripts.notice_reader_rehearsal.run import APP, DB, PSQL, Rehearsal, migration_context
from scripts.notice_reader_rehearsal.run import HERE as FIXTURE

HERE = Path(__file__).resolve().parent
OP = "notice_rehearsal_operator"
RUNTIME = "notice_rehearsal_runtime"
FILES = ("inventory.sql", "manage.py")


def exercise(h: Rehearsal, dependency_image: str | None) -> None:
    transport = h.scratch / "transport"
    transport.mkdir()
    for name in ("Dockerfile.postgres", "db-entrypoint", "pg_hba.conf", "pg_ident.conf"):
        shutil.copyfile(FIXTURE / name, transport / name)
    hba = transport / "pg_hba.conf"
    hba.write_text(
        f"local {DB} {APP},{RUNTIME} peer map=app_uid\nlocal {DB} {OP} peer map=operator_uid\n" + hba.read_text()
    )
    ident = transport / "pg_ident.conf"
    ident.write_text(
        ident.read_text()
        + f"\napp_uid notice_migrator {APP}\napp_uid notice_runtime {RUNTIME}\noperator_uid notice_operator {OP}\n"
    )
    dbfile = transport / "Dockerfile.postgres"
    dbfile.write_text(
        dbfile.read_text() + "\nRUN adduser -H -D -u 47026 -G notice_socket notice_operator"
        " && adduser -H -D -u 47027 -G notice_socket notice_runtime\n"
    )
    mig = h.scratch / "migration"
    migration_context(mig)
    if dependency_image:
        # Reuse only dependencies. Replace the cached source trees, not an overlay
        # that might retain migrations or modules deleted by the candidate.
        assert re.fullmatch(r"[a-z0-9][a-z0-9_.-]*:[a-zA-Z0-9_.-]+", dependency_image)
        h.docker("image", "inspect", dependency_image)
        (mig / "Dockerfile").write_text(
            f"FROM {dependency_image}\nWORKDIR /app\n"
            "RUN rm -rf alembic app workers rules scripts\n"
            "COPY alembic.ini ./\nCOPY alembic ./alembic\nCOPY app ./app\n"
            "COPY workers ./workers\nCOPY rules ./rules\nCOPY scripts ./scripts\n"
        )
    for file in FILES:
        shutil.copyfile(HERE / file, mig / "scripts" / file)
    db_image = h.image("db", "Dockerfile.postgres")
    image = h.image("migration", "Dockerfile", migration=True)
    h.docker("volume", "create", "--label", f"e23.notice-rehearsal={h.prefix}", h.volume)
    h.cleanup.append(("volume", "rm", h.volume))
    db = h.container(
        "db",
        db_image,
        "--network",
        "none",
        "--mount",
        h.mount(readonly=False),
        "--tmpfs",
        "/var/lib/postgresql/data:nosuid,nodev,noexec,size=192m",
    )
    h.audit_container(db, "none", True)
    h.await_ready(lambda: h.exec(db, *PSQL, "-Atc", "SELECT 1", user="postgres"))
    h.exec(
        db,
        *PSQL,
        user="postgres",
        data=(FIXTURE / "full-schema-setup.sql").read_text().split(f"CREATE ROLE {READER}")[0],
    )
    h.exec(
        db,
        *PSQL,
        user="postgres",
        data=f"CREATE ROLE {OP} LOGIN SUPERUSER PASSWORD NULL; CREATE ROLE {RUNTIME} LOGIN PASSWORD NULL;",
    )

    def container(name: str, uid: int, *options: str) -> str:
        result = h.container(
            name,
            image,
            "--network",
            "none",
            "--user",
            f"{uid}:47023",
            "--cap-drop",
            "ALL",
            "--mount",
            h.mount(readonly=True),
            *options,
            entrypoint="/bin/sleep",
            args=("infinity",),
        )
        h.audit_container(result, "none", False)
        return result

    app = container("app", 47025)
    authority = container("operator", 47026, "--tmpfs", "/run/control:mode=0700,uid=47026,gid=47023")
    admin = (*PSQL, "-d", DB, "-At")
    env = ("/usr/bin/env", "-i", "/usr/local/bin/python", "-B")
    tool = (*env, "/app/scripts/manage.py", "--socket", "/notice-socket", "--database", DB, "--user", OP)

    def sql(text: str) -> str:
        return h.exec(db, *admin, user="postgres", data=text)

    def runtime(text: str) -> str:
        return h.exec(db, *admin, "-U", RUNTIME, user="47027:47023", data=text)

    def reader(text: str) -> str:
        return h.exec(db, *admin, "-U", READER, "-v", "VERBOSITY=verbose", user="47023:47023", data=text)

    def no_reader(reason: str, text: str) -> None:
        try:
            reader(text)
        except RuntimeError as exc:
            assert reason in str(exc), exc
        else:
            raise AssertionError(f"unexpected reader access: {reason}")

    def op(*args: str) -> dict[str, Any]:
        return cast(dict[str, Any], json.loads(h.exec(authority, *tool, *args, timeout=35)))

    def fails(reason: str, *args: str) -> None:
        try:
            op(*args)
        except RuntimeError as exc:
            assert reason in str(exc), exc
        else:
            raise AssertionError(f"expected STOP: {reason}")

    out = h.exec(app, *env, "-m", "scripts.full_migrate", "migrate", timeout=120)
    assert out == "e23ret001", out
    assert sql("SELECT version_num FROM public.alembic_version") == out
    h.exec(db, *admin, user="postgres", data=(FIXTURE / "seed.sql").read_text())
    sql(
        f"GRANT USAGE ON SCHEMA public TO {RUNTIME}; "
        f"GRANT SELECT (code) ON public.business_operator_messages TO {RUNTIME};"
    )
    before = op("inventory")
    snap = before["inventory"]
    assert sum(bool(x[-1]) for x in snap["routine"]) == 19
    base = before["sha256"]
    print(f"PASS PostgreSQL {snap['identity'][0][3]} migrated to {out}; baseline {base}")
    plan = {
        "before": base,
        "release": subprocess.check_output(
            ["git", "rev-parse", "HEAD"],  # noqa: S607 - fixed fixture command
            cwd=HERE,
            text=True,
        ).strip(),
        "protected": ["postgres", APP, OP, RUNTIME],
        "excluded": {},
        "future_execute": {APP: [RUNTIME]},
        "approval": "synthetic full-schema rehearsal only",
    }
    plan_path = "/run/control/plan.json"
    checkpoint = "/run/control/rollback.json"
    h.exec(authority, "/bin/sh", "-ec", 'umask 077; set -C; cat > "$1"', "--", plan_path, data=encode(plan).decode())
    invocation = ("apply", "--plan", plan_path, "--checkpoint", checkpoint, "--authorize", digest(plan))
    fails("approval hash mismatch", *invocation[:-1], "unapproved")
    sql("ALTER ROLE notice_rehearsal_runtime CONNECTION LIMIT 9")
    drifted = op("inventory")
    fails("baseline drift", *invocation)
    assert op("inventory") == drifted
    sql("ALTER ROLE notice_rehearsal_runtime CONNECTION LIMIT -1")
    assert op("inventory") == before
    collision = "/run/control/collision.json"
    h.exec(authority, "/bin/sh", "-ec", 'umask 077; set -C; cat > "$1"', "--", collision, data="retained evidence")
    fails("File exists", *invocation[:4], collision, *invocation[5:])
    assert op("inventory") == before
    assert h.exec(authority, "/bin/cat", collision) == "retained evidence"
    print("PASS approval mismatch, baseline drift and checkpoint collision stop without ACL or reader changes")
    sealed = op(*invocation)
    no_reader("is not permitted to log in", "SELECT 1;")
    checkpoint_value = json.loads(h.exec(authority, "/bin/cat", checkpoint))
    inverse = ("rollback", "--checkpoint", checkpoint, "--authorize", digest(checkpoint_value))
    assert sealed["sha256"] == op("inventory")["sha256"] == checkpoint_value["after"]
    assert sum(item[0] == "routine" and item[-1] == RUNTIME for item in checkpoint_value["direct"]) == 11
    print(
        "PASS sealed reader; compensating owner-issued TEMP and 11 EXECUTE grants for non-owner; "
        "checked catalog delta and commit readback"
    )
    print(h.exec(app, *env, "-m", "scripts.full_migrate", "app-check"))
    routine = next(x[1] for x in snap["routine"] if x[-1])
    runtime_sql = f"""
      BEGIN; CREATE TEMP TABLE proof(i int);
      SELECT has_function_privilege(current_user, 'public.{routine}()', 'EXECUTE'),
        has_column_privilege(current_user, 'public.business_operator_messages', 'code','SELECT'),
        has_column_privilege(current_user, 'public.business_operator_messages', 'payload','SELECT'); ROLLBACK;
    """
    assert "t|t|f" in runtime(runtime_sql)
    assert "t|f" in sql(f"""
       BEGIN; SET LOCAL ROLE {APP}; CREATE FUNCTION public.e23_default_probe() RETURNS int LANGUAGE sql AS 'SELECT 1';
       SELECT has_function_privilege('{RUNTIME}', 'public.e23_default_probe()', 'EXECUTE'),
         has_function_privilege('{READER}', 'public.e23_default_probe()', 'EXECUTE'); ROLLBACK;
    """)
    assert "25006" in h.exec(
        db,
        *admin,
        user="postgres",
        data=f"""\nBEGIN READ ONLY; SET LOCAL ROLE {READER};
       DO $$ BEGIN PERFORM pg_catalog.lo_create(0); RAISE EXCEPTION 'read-only failed open';
       EXCEPTION WHEN read_only_sql_transaction THEN RAISE NOTICE '25006'; END $$; ROLLBACK;
    """,
        merge_stderr=True,
    )
    assert "t" in sql(f"BEGIN; SET LOCAL ROLE {READER}; SELECT pg_catalog.lo_create(0) <> 0; ROLLBACK;").splitlines()
    assert not op("inventory")["inventory"].get("large_object")
    print(
        "PASS built-in LO unchanged: explicit READ ONLY rejects 25006; "
        "rollback-only writable probe retains capability, commits no object"
    )
    sql(f"ALTER ROLE {READER} LOGIN")
    counts = reader(
        "BEGIN READ ONLY; SELECT count(code), count(kind), count(created_at) "
        "FROM public.business_operator_messages; ROLLBACK;"
    )
    assert all(int(n) > 0 for n in counts.splitlines()[1].split("|")), counts
    for statement in (
        "SELECT payload FROM public.business_operator_messages",
        "SELECT message_key FROM public.business_operator_messages",
        "SELECT * FROM public.business_operator_messages",
        "SELECT email FROM public.users",
        "CREATE TEMP TABLE should_deny(i int)",
        "DELETE FROM public.business_operator_messages WHERE false",
        f"SELECT public.{routine}()",
        f"SET ROLE {APP}",
    ):
        no_reader("42501", f"BEGIN; {statement}; ROLLBACK;")
    print("PASS sealed peer admission denied; isolated login can read three columns but not restricted SQL paths")
    drifted = op("inventory")
    fails("post-provisioning drift", *inverse)
    assert op("inventory") == drifted
    sql(f"ALTER ROLE {READER} NOLOGIN")
    assert op(*inverse)["sha256"] == base
    assert op("inventory") == before
    assert "t|t|f" in runtime(runtime_sql)
    fails("post-provisioning drift", *inverse)
    print(
        "PASS rollback refuses active-role drift and replay; restored exact canonical preimage and non-owner privileges"
    )


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("run without optimization")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dependency-image", help="reuse a trusted local backend image for dependencies only")
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="e23-reader-acl-") as directory:
        rehearsal = Rehearsal(Path(directory))
        try:
            exercise(rehearsal, options.dependency_image)
        finally:
            rehearsal.close()
