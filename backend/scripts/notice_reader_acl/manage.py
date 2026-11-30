"""E23 operator-only ACL inventory, sealed provisioning, and guarded rollback (PostgreSQL 16)."""

import argparse
import asyncio
import hashlib
import json
import os
import re
import stat
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from typing import Any

import asyncpg  # type: ignore[import-untyped]

READER = "archemap_hermes_notice"
LEGACY_REVISION = "e23d7b001"
RETENTION_REVISION = "e23ret001"
COLUMNS = {"code", "kind", "created_at"}
TABLE = "public.business_operator_messages"
COVERAGE = "e23_retention_coverage"
GATE = "e23_retention_gate"
COVERAGE_DEFINITION = (
    "SELECT expired_through, d7_affected_before FROM public.e23_retention_gate WHERE singleton OFFSET 0;"
)
LEGACY_ROUTINES = {
    "business_usage_reject_mutation",
    "guard_child_questionnaire_answer_mutation",
    "guard_child_questionnaire_session_mutation",
    "guard_child_segment_generation_mutation",
    "guard_self_readiness_evidence",
    "prevent_profile_birth_data_revision_deletion",
    "prevent_profile_birth_data_revision_fact_changes",
    "reject_business_event_mutation",
    "reject_child_artifact_mutation",
    "reject_payment_merchant_provenance_change",
    "reject_yookassa_binding_change",
}
# These are never transfer targets. PUBLIC execution is a STOP, including on helper/trigger routines.
# name: (argument types, result, returns-set, definer, language, has-UTC-setting)
PRIVATE_ROUTINES = {
    "e23_capture_child_usage_lineage": ("", "trigger", False, True, "plpgsql", True),
    "e23_check_analytics_owner": ("uuid", "void", False, False, "plpgsql", False),
    "e23_erase_analytics": ("uuid", "jsonb", False, True, "sql", False),
    "e23_expire_analytics": ("", "jsonb", False, True, "sql", False),
    "e23_guard_analytics_owner": ("", "trigger", False, True, "plpgsql", False),
    "e23_lock_analytics_insert": ("", "trigger", False, True, "plpgsql", False),
    "e23_remove_analytics": ("uuid, boolean", "jsonb", False, False, "plpgsql", True),
    "e23_retention_event_ids": ("uuid, timestamp with time zone", "uuid", True, False, "sql", False),
}
SQL = Path(__file__).with_name("inventory.sql").read_text(encoding="utf-8")
Snapshot = dict[str, list[Any]]
Change = tuple[str, str, str, str]  # scope, object name, owner, grantee (empty = PUBLIC)


class StopError(Exception):
    """A required invariant was not proved."""


def require(condition: object, message: str) -> None:
    if not condition:
        raise StopError(message)


def encode(value: object) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True).encode()


def digest(value: object) -> str:
    return hashlib.sha256(encode(value)).hexdigest()


def ident(name: str) -> str:
    require(isinstance(name, str) and 0 < len(name.encode()) <= 63 and "\x00" not in name, "invalid DB identifier")
    return '"' + name.replace('"', '""') + '"'


@contextmanager
def private_parent(path: Path) -> Iterator[int]:
    require(path.is_absolute() and ".." not in path.parts and bool(path.name), "use an absolute private artifact path")
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open("/", flags)
    try:
        for part in path.parent.parts[1:]:
            child = os.open(part, flags, dir_fd=fd)
            os.close(fd)
            fd = child
            info = os.fstat(fd)
            require(info.st_uid in {0, os.geteuid()} and not info.st_mode & 0o022, "untrusted artifact directory")
        info = os.fstat(fd)
        require(
            info.st_uid == os.geteuid() and stat.S_IMODE(info.st_mode) == 0o700,
            "require a private 0700 artifact directory",
        )
        yield fd
    finally:
        os.close(fd)


def read_private(path: Path) -> Any:
    with private_parent(path) as parent:
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        require(
            stat.S_ISREG(info.st_mode)
            and info.st_uid == os.geteuid()
            and stat.S_IMODE(info.st_mode) == 0o600
            and info.st_nlink == 1,
            "approval/checkpoint must be a private operator-owned regular file",
        )
        data = stream.read(262145)
        require(len(data) <= 262144, "approval/checkpoint too large")
    return json.loads(data)


def write_private(path: Path, value: object) -> None:
    with private_parent(path) as parent:
        fd = os.open(path.name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=parent)
        with os.fdopen(fd, "wb") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(encode(value) + b"\n")
            stream.flush()
            os.fsync(stream.fileno())
        os.fsync(parent)


async def inventory(db: asyncpg.Connection) -> Snapshot:
    rows = await db.fetch(SQL)
    require(len(rows) <= 12000, "inventory exhausted its row budget")
    result: Snapshot = {}
    for section, item in rows:
        result.setdefault(section, []).append(json.loads(item))
    return result


def shape(s: Snapshot) -> tuple[set[str], list[Change]]:
    identity = s["identity"][0]
    require(s.get("revision") in ([LEGACY_REVISION], [RETENTION_REVISION]), "unexpected Alembic revision")
    retention = s["revision"] == [RETENTION_REVISION]
    require(identity[4:] == ["off", None], "expected Unix socket and lo_compat_privileges=off")
    require({x[1] for x in s["schema"]} == {"pg_catalog", "pg_toast", "information_schema", "public"}, "extra schema")
    require({x[0] for x in s["extension"]} == {"plpgsql"}, "unexpected extension")
    require(not any(s.get(k) for k in ("type", "fdw", "large_object")), "unmodeled type, FDW or existing large object")
    require(
        all(x[2] in {"r", "p", "i", "I", "S", "v"} and not any(x[4:]) for x in s["rel"]),
        "unmodeled relation or RLS",
    )
    notice = [x for x in s["rel"] if x[1] == "business_operator_messages" and x[2] == "r"]
    require(len(notice) == 1, "missing ordinary notice table")
    types = {x[2]: x[3] for x in s["column"] if x[0] == notice[0][0]}
    require(
        types.get("created_at") == "timestamp with time zone"
        and all(types.get(k, "").startswith(("text", "character varying")) for k in {"code", "kind"}),
        "unexpected notice column types",
    )
    dbid, dbname, dbowner, *_ = next(x for x in s["db"] if x[1] == identity[1])
    schemaid = next(x[0] for x in s["schema"] if x[1] == "public")
    targets: dict[tuple[str, int], Change] = {("db", dbid): ("db", dbname, dbowner, "")}
    owners = {dbowner, *(x[3] for x in s["rel"])}
    views = [x for x in s["rel"] if x[2] == "v"]
    gate_owner = None
    if retention:
        require(len(views) == 1 and views[0][1] == COVERAGE, "unexpected retention view inventory")
        view, _, _, owner, *_ = views[0]
        gates = [x for x in s["rel"] if x[1] == GATE and x[2] == "r"]
        require(len(gates) == 1 and gates[0][3] == owner, "unexpected retention gate/view ownership")
        gate_owner = owner
        coverage = hashlib.sha256(COVERAGE_DEFINITION.encode()).hexdigest()
        require(s.get("view") == [[view, None, 0, coverage]], "unexpected retention view definition or options")
        require(
            [x[2:] for x in s["column"] if x[0] == view]
            == [["expired_through", "timestamp with time zone"], ["d7_affected_before", "timestamp with time zone"]],
            "unexpected retention view columns",
        )
        targets["rel", view] = ("rel", COVERAGE, owner, "")
    else:
        require(not views and not s.get("view"), "unmodeled relation or RLS")
    routines = [x for x in s.get("routine", []) if x[-1]]
    expected_names = LEGACY_ROUTINES | (PRIVATE_ROUTINES.keys() if retention else set())
    require(
        len(routines) == len(expected_names) and {x[1] for x in routines} == expected_names,
        "unexpected application routine inventory",
    )
    private_oids = set()
    for oid, name, args, owner, kind, result, returns_set, definer, language, config, _, _ in routines:
        owners.add(owner)
        require(kind == "f", "unmodeled app routine kind")
        if name in PRIVATE_ROUTINES:
            settings = ["search_path=pg_catalog, pg_temp"]
            if PRIVATE_ROUTINES[name][-1]:
                settings.append("TimeZone=UTC")
            require(
                (args, result, returns_set, definer, language) == PRIVATE_ROUTINES[name][:-1] and config == settings,
                "unexpected retention routine signature or security settings",
            )
            require(not definer or owner == gate_owner, "unexpected retention definer owner")
            private_oids.add(oid)
        else:
            require(
                (args, result, returns_set, definer, language) == ("", "trigger", False, False, "plpgsql"),
                "unmodeled legacy routine",
            )
            targets["routine", oid] = ("routine", name, owner, "")
    inherited = []
    for scope, oid, _, grantor, grantee, priv, grantable in s["acl"]:
        if grantee is not None:
            continue
        target = targets.get((scope, oid))
        if scope == "routine" and oid in private_oids:
            raise StopError("unexpected PUBLIC retention routine ACL")
        if (scope in {"rel", "column"} and not (target and priv == "SELECT")) or (
            scope == "schema" and oid == schemaid and priv != "USAGE"
        ):
            raise StopError("unexpected PUBLIC application ACL")
        if scope == "db" and oid == dbid and priv not in {"CONNECT", "TEMPORARY"}:
            raise StopError("unexpected PUBLIC target DB ACL")
        if target and priv == privilege(scope):
            require(grantor == target[2] and not grantable, "unexpected PUBLIC grant provenance")
            inherited.append(target)
    require(
        not any(
            ns in {0, schemaid} and any(e[1] is None for e in entries) for _, ns, _, entries in s.get("default", [])
        ),
        "unexpected custom PUBLIC defaults",
    )
    return owners, sorted(inherited)


def privilege(scope: str) -> str:
    return {"db": "TEMPORARY", "routine": "EXECUTE", "rel": "SELECT"}[scope]


async def acl(db: asyncpg.Connection, change: Change, grant: bool) -> None:
    scope, name, owner, grantee = change
    priv = privilege(scope)
    require(scope != "rel" or name == COVERAGE, "invalid view transfer target")
    target = {
        "db": f"DATABASE {ident(name)}",
        "routine": f"FUNCTION public.{ident(name)}()",
        "rel": f"TABLE public.{ident(name)}",
    }[scope]
    role = ident(grantee) if grantee else "PUBLIC"
    await db.execute(f"SET LOCAL ROLE {ident(owner)}")
    await db.execute(
        f"GRANT {priv} ON {target} TO {role}" if grant else f"REVOKE {priv} ON {target} FROM {role} RESTRICT"
    )
    await db.execute("RESET ROLE")


async def default_acl(db: asyncpg.Connection, creator: str, grantee: str, grant: bool) -> None:
    role = ident(grantee) if grantee else "PUBLIC"
    prefix = f"ALTER DEFAULT PRIVILEGES FOR ROLE {ident(creator)}"
    await db.execute(f"SET LOCAL ROLE {ident(creator)}")
    await db.execute(
        f"{prefix} GRANT EXECUTE ON FUNCTIONS TO {role}"
        if grant
        else f"{prefix} REVOKE EXECUTE ON FUNCTIONS FROM {role} RESTRICT"
    )
    await db.execute("RESET ROLE")


def approve(s: Snapshot, plan: dict[str, Any]) -> tuple[list[str], dict[str, list[str]], list[Change]]:
    require(
        set(plan) == {"before", "release", "protected", "excluded", "future_execute", "approval"},
        "unexpected approval shape",
    )
    require(plan["before"] == digest(s), "baseline drift")
    require(bool(re.fullmatch(r"[0-9a-f]{7,40}", plan["release"])), "missing externally verified release SHA")
    require(isinstance(plan["approval"], str) and bool(plan["approval"].strip()), "missing operator decision reference")
    owners, inherited = shape(s)
    roles = {row[0]: row for row in s["role"] if not row[0].startswith("pg_")}
    require(READER not in roles, "reader role must not exist before provisioning")
    protected, excluded, future = plan["protected"], plan["excluded"], plan["future_execute"]
    require(isinstance(protected, list) and all(isinstance(x, str) for x in protected), "invalid protected roles")
    require(
        isinstance(excluded, dict) and all(isinstance(v, str) and v.strip() for v in excluded.values()),
        "missing exclusion rationale",
    )
    require(
        set(protected).isdisjoint(excluded) and set(protected) | set(excluded) == roles.keys(),
        "classify every nonstock role",
    )

    schema_owner = next(x[2] for x in s["schema"] if x[1] == "public")
    if schema_owner != "pg_database_owner":
        owners.add(schema_owner)
    require(owners | {s["identity"][0][2]} <= set(protected), "owner/operator missing from preservation list")
    require(
        isinstance(future, dict) and bool(future) and future.keys() <= set(protected), "invalid future routine creators"
    )
    require(
        {r for r, row in roles.items() if row[-1] and not row[1]} <= future.keys(),
        "unreviewed effective schema creator",
    )
    require(
        not any(x[0] in future and x[2] == "f" for x in s.get("default", [])),
        "existing creator routine defaults require separate review",
    )
    for creator, recipients in future.items():
        require(
            isinstance(recipients, list) and all(isinstance(x, str) for x in recipients), "invalid default recipients"
        )
        require(
            len(set(recipients)) == len(recipients) and set(recipients) <= set(protected) - {creator},
            "invalid default EXECUTE beneficiaries",
        )
    require(
        len(set(protected)) == len(protected) and len(protected) * len(inherited) <= 1000,
        "transfer budget or duplicate roles",
    )
    return protected, future, inherited


async def effective(db: asyncpg.Connection, roles: list[str], targets: list[Change]) -> dict[Change, tuple[bool, bool]]:
    result: dict[Change, tuple[bool, bool]] = {}
    for scope, name, owner, _ in targets:
        fn = {"db": "has_database_privilege", "routine": "has_function_privilege", "rel": "has_table_privilege"}[scope]
        obj = {"db": name, "routine": f"public.{ident(name)}()", "rel": f"public.{ident(name)}"}[scope]
        priv = privilege(scope)
        rows = await db.fetch(
            # fn is one of three fixed built-ins, all values are bound.
            f"SELECT name, {fn}(name, $2::text, $3::text), "  # noqa: S608
            f"{fn}(name, $2::text, $3::text || ' WITH GRANT OPTION') FROM unnest($1::text[]) r(name)",
            roles,
            obj,
            priv,
        )
        result.update({(scope, name, owner, role): (allowed, option) for role, allowed, option in rows})
    return result


def stable_surface(s: Snapshot) -> Snapshot:
    """Exclude only the role, dependency and ACL collections intentionally edited by this tool."""
    return {k: v for k, v in s.items() if k not in {"role", "reader_dependency", "acl", "default"}}


def verify_delta(
    before: Snapshot, after: Snapshot, public: list[Change], direct: list[Change], future: dict[str, list[str]]
) -> None:
    require(stable_surface(before) == stable_surface(after), "catalog changed during apply")
    roles = [x for x in after["role"] if x[0] != READER]
    require(roles == before["role"], "non-reader roles changed during apply")
    dbid = next(x[0] for x in before["db"] if x[1] == before["identity"][0][1])
    schema = next(x for x in before["schema"] if x[1] == "public")
    table = next(x for x in before["rel"] if x[1] == "business_operator_messages")
    dbowner = next(x[2] for x in before["db"] if x[0] == dbid)
    schema_owner = dbowner if schema[2] == "pg_database_owner" else schema[2]
    expected = {tuple(x) for x in before["acl"]}
    for scope, name, owner, role in [*public, *direct]:
        if scope == "db":
            oid = dbid
        else:
            items = before["routine"] if scope == "routine" else before["rel"]
            oid = next(x[0] for x in items if x[1] == name and (scope != "routine" or x[-1]))
        entry = (scope, oid, 0, owner, role or None, privilege(scope), False)
        (expected.add if role else expected.remove)(entry)
    # The public schema may record pg_database_owner itself as the grantor.
    actual = {tuple(x) for x in after["acl"]}
    schema_grants = {x for x in actual if x[:3] == ("schema", schema[0], 0) and x[4:] == (READER, "USAGE", False)}
    require(
        len(schema_grants) == 1 and next(iter(schema_grants))[3] in {schema_owner, schema[2]}, "schema grant provenance"
    )
    expected.update(schema_grants)
    expected.add(("db", dbid, 0, dbowner, READER, "CONNECT", False))
    expected.update(
        ("column", table[0], x[1], table[3], READER, "SELECT", False)
        for x in before["column"]
        if x[0] == table[0] and x[2] in COLUMNS
    )
    require(expected == actual, "unexpected ACL delta")
    defaults = [x for x in after.get("default", []) if not (x[0] in future and x[1:3] == [0, "f"])]
    require(defaults == before.get("default", []), "unexpected default ACL delta")
    for creator, recipients in future.items():
        matches = [x[3] for x in after.get("default", []) if x[:3] == [creator, 0, "f"]]
        require(
            len(matches) == 1
            and {tuple(x) for x in matches[0]} == {(creator, r, "EXECUTE", False) for r in [creator, *recipients]},
            "unexpected creator routine defaults",
        )
    (reader,) = [x for x in after["role"] if x[0] == READER]
    require(reader[1:] == [False] * 8 + [2, None, True, False], "reader not sealed, or reader capability mismatch")
    require(
        {tuple(x) for x in after["reader_dependency"]}
        == {(0, "pg_database", dbid, 0, "a"), (dbid, "pg_namespace", schema[0], 0, "a")}
        | {(dbid, "pg_class", table[0], x[1], "a") for x in before["column"] if x[0] == table[0] and x[2] in COLUMNS},
        "unexpected reader dependency",
    )
    _, left = shape(after)
    require(not left, "PUBLIC TEMP, app EXECUTE or coverage SELECT remains")


async def apply(db: asyncpg.Connection, before: Snapshot, plan: dict[str, Any], checkpoint: Path) -> str:
    roles, future, inherited = approve(before, plan)
    prior = await effective(db, roles, inherited)
    for change in inherited:
        await acl(db, change, False)
    lost = await effective(db, roles, inherited)
    direct = sorted(change for change, (allowed, _) in prior.items() if allowed and not lost[change][0])
    for change in direct:
        await acl(db, change, True)
    require(await effective(db, roles, inherited) == prior, "protected ACL/grant-option preservation failed")
    for creator, recipients in future.items():
        await default_acl(db, creator, "", False)
        for role in recipients:
            await default_acl(db, creator, role, True)
    await db.execute(
        f"CREATE ROLE {READER} NOLOGIN NOINHERIT NOSUPERUSER NOCREATEDB NOCREATEROLE "
        "NOREPLICATION NOBYPASSRLS CONNECTION LIMIT 2 PASSWORD NULL"
    )
    dbname = before["identity"][0][1]
    await db.execute(f"GRANT CONNECT ON DATABASE {ident(dbname)} TO {READER}")
    await db.execute(f"GRANT USAGE ON SCHEMA public TO {READER}")
    await db.execute(f"GRANT SELECT (created_at, code, kind) ON {TABLE} TO {READER}")
    after = await inventory(db)
    verify_delta(before, after, inherited, direct, future)
    journal = {"plan": plan, "after": digest(after), "public": inherited, "direct": direct}
    write_private(checkpoint, journal)
    return digest(after)


async def rollback(db: asyncpg.Connection, state: Snapshot, journal: dict[str, Any]) -> str:
    require(set(journal) == {"plan", "after", "public", "direct"}, "invalid checkpoint")
    require(digest(state) == journal["after"], "post-provisioning drift: no rollback attempted")
    require(
        not await db.fetchval("SELECT EXISTS (SELECT FROM pg_stat_activity WHERE usename = $1)", READER),
        "reader still connected",
    )
    dbname = state["identity"][0][1]
    await db.execute(f"REVOKE SELECT (created_at, code, kind) ON {TABLE} FROM {READER} RESTRICT")  # noqa: S608
    await db.execute(f"REVOKE USAGE ON SCHEMA public FROM {READER} RESTRICT")
    await db.execute(f"REVOKE CONNECT ON DATABASE {ident(dbname)} FROM {READER} RESTRICT")
    await db.execute(f"DROP ROLE {READER}")  # RESTRICT by design; never use DROP OWNED.
    for scope, name, owner, role in journal["direct"]:
        require(bool(role), "invalid direct inverse")
        await acl(db, (scope, name, owner, role), False)
    for scope, name, owner, role in journal["public"]:
        require(role == "", "invalid PUBLIC inverse")
        await acl(db, (scope, name, owner, role), True)
    for creator, recipients in journal["plan"]["future_execute"].items():
        for role in recipients:
            await default_acl(db, creator, role, False)
        await default_acl(db, creator, "", True)
    restored = await inventory(db)
    require(digest(restored) == journal["plan"]["before"], "inverse did not exactly restore reviewed ACL inventory")
    return digest(restored)


async def run(args: argparse.Namespace) -> dict[str, Any]:
    require(
        Path(args.socket).is_absolute() and not any(c in args.socket for c in ",\n\r"),
        "one absolute socket directory required",
    )
    require(bool(re.fullmatch(r"[a-z_][a-z_0-9]*", args.database)), "invalid database name")
    require(bool(re.fullmatch(r"[a-z_][a-z_0-9]*", args.user)), "invalid operator role")
    require(1 <= args.port <= 65535, "invalid PostgreSQL port")
    mutating = args.action != "inventory"
    value: dict[str, Any] = {}
    if mutating:
        value = read_private(args.plan if args.action == "apply" else args.checkpoint)
        require(args.authorize == digest(value), "approval hash mismatch")
    async with asyncio.timeout(30):
        db = await asyncpg.connect(
            host=args.socket,
            port=args.port,
            database=args.database,
            user=args.user,
            password="",  # No credentials or password-file discovery; intended authentication is peer.
            ssl=False,
            timeout=3,
            server_settings={
                "search_path": "pg_catalog",
                "timezone": "UTC",
                "statement_timeout": "3000",
                "lock_timeout": "1000",
                "idle_in_transaction_session_timeout": "5000",
                "application_name": "e23_reader_acl_operator",
            },
        )
        try:
            async with db.transaction(
                isolation="read_committed" if mutating else "repeatable_read", readonly=not mutating
            ):
                server, superuser, local, user, database = await db.fetchrow(
                    "SELECT current_setting('server_version_num')::int, current_setting('is_superuser') = 'on', "
                    "inet_client_addr() IS NULL, session_user, current_database()"
                )
                require(
                    160000 <= server < 170000
                    and superuser
                    and local
                    and user == args.user
                    and database == args.database,
                    "expected explicit PG16 local DBA identity",
                )
                if mutating:
                    require(
                        await db.fetchval("SELECT pg_try_advisory_xact_lock(2307001)"),
                        "another E23 ACL operator is active",
                    )
                    await db.execute(
                        "LOCK TABLE public.alembic_version IN SHARE MODE; "
                        "LOCK TABLE public.business_operator_messages IN ACCESS SHARE MODE"
                    )
                before = await inventory(db)
                if not mutating:
                    return {"sha256": digest(before), "inventory": before}
                expected = await (
                    apply(db, before, value, args.checkpoint) if args.action == "apply" else rollback(db, before, value)
                )
            # Same backend, fresh transaction/snapshot, after confirmed COMMIT.
            async with db.transaction(isolation="repeatable_read", readonly=True):
                require(
                    digest(await inventory(db)) == expected,
                    "COMMIT returned; readback drifted, reconcile before retrying",
                )
            return {"action": args.action, "sha256": expected}
        finally:
            await db.close(timeout=2)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--socket", required=True)
    parser.add_argument("--database", required=True)
    parser.add_argument("--user", required=True)
    parser.add_argument("--port", type=int, default=5432)
    sub = parser.add_subparsers(dest="action", required=True)
    sub.add_parser("inventory")
    for action in ("apply", "rollback"):
        cmd = sub.add_parser(action)
        cmd.add_argument("--authorize", required=True)
        cmd.add_argument("--checkpoint", required=True, type=Path)
        if action == "apply":
            cmd.add_argument("--plan", required=True, type=Path)
    args = parser.parse_args()
    # Prevent inherited libpq/asyncpg variables from acting as alternate configuration.
    for key in tuple(os.environ):
        if key.startswith("PG"):
            del os.environ[key]
    try:
        print(encode(asyncio.run(run(args))).decode())
    except (StopError, asyncpg.PostgresError, OSError, TimeoutError, ValueError, TypeError, KeyError) as exc:
        parser.exit(2, f"STOP: {exc}\nCheck a fresh read-only inventory before retrying any write.\n")


if __name__ == "__main__":
    main()
