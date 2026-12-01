# E23 notice reader: operator-only PostgreSQL ACL procedure

**Production is STOP.** This is not an Alembic revision, application startup hook, login activation procedure, or authorization to run against production. The last reported production observations were release `a70372a`, Alembic `e23d7b001`, no reader role, `PUBLIC TEMP`, 11 `PUBLIC`-executable application routines and one relation owner. Those observations are insufficient to select who must retain access. Keep the S07 command disabled and its relay paused.

## What the tool changes

`manage.py` is for a local PostgreSQL 16 DBA via an explicitly named Unix socket/database/user, with the release-pinned Python 3.12 and `asyncpg`. It runs fixed SQL only; no DSN, password file, SQL input, or TCP fallback. `inventory` uses a `REPEATABLE READ READ ONLY` transaction, a 3-second connection and statement budget, a 1-second lock timeout, a 30-second outer operation budget and a hard 12,000-row catalog output cap (overflow is STOP). It returns a private JSON inventory and SHA-256; it reads the migration marker but no business rows, role passwords, routine source or role-setting values. It lists role attributes/memberships, effective DB CONNECT/schema CREATE, object/column identities and owners, normalized ACL edges including grants from `PUBLIC`, creator defaults, and large-object/catalog exceptions.

`apply` removes only `PUBLIC TEMP` on the target DB and `PUBLIC EXECUTE` on reviewed ordinary, zero-argument, security-invoker trigger routines in `public`. It retains `PUBLIC CONNECT`/schema `USAGE` if present and adds explicit grants of those two capabilities and exactly `SELECT (created_at, code, kind)` to the new `archemap_hermes_notice` role. Protected roles get owner-issued compensating grants only when they would otherwise lose effective access; the before/after effective permission **and grant-option** matrix must match. No table/column grants to existing roles are changed. For each reviewed DDL creator it removes the stock global routine `PUBLIC EXECUTE` default and sets the explicitly approved future beneficiaries. PostgreSQL applies this default at creation for the actual `current_user`; it is global within the target DB, not an `IN SCHEMA public` revoke. Existing custom routine defaults for those creators, unsupported schema objects, existing large objects, RLS, unexpected `PUBLIC` access, or drift are STOP, not licenses to broaden the change.

The reader is created **NOLOGIN**, with no password, membership, ownership or elevated attributes. Neither network admission nor the application flag is changed. No catalog built-in is revoked. This is not an arbitrary-SQL sandbox: a reader in an explicitly read-only transaction cannot create a large object (disposable test returned `25006`); an arbitrary writable transaction under the reader can still use stock `pg_catalog.lo_create(0)`. The writable demonstration rolled back; nothing was committed. Default-transaction-read-only is overridable, and restricting `TEMP` does not fix this path. Do not expose SQL, put DBA access behind SSH, or remove stock built-ins without a separate, evidence-backed compatibility/security design. The allowlist is for application ACLs, not stock PostgreSQL capabilities (including metadata), and the column ACL is not row scope: deployed isolation depends on the fixed read-only server command and its notice filters, private peer socket and restricted transport. If the operating requirement is that an arbitrary reader SQL session cannot write anything, this design is **not** sufficient; keep it sealed.

## Before approval: required DBA inventory and decisions

1. Verify the actual release SHA, exact DB identity (system identifier, DB name and OID, server version, DBA identity), reviewable tooling identity, revision, and current topology. Freeze schema/migration writers, role/ACL/default/security changes (including other DBA sessions on the cluster), and any producers that create DB objects for the entire operation and immediate readback. The advisory lock serializes only this tooling; it is not a global DDL lock. Obtain a current backup and verify isolated restore. Name the rollback owner and window.
2. Collect the inventory below. Map **every** nonstock role to approved protected use or a justified exclusion. Identify actual current/session roles of API, workers, scheduler, watchdog, migrations, DBA, backup/monitoring/maintenance and group roles (`INHERIT`, `SET ROLE`, grant options and cross-environment/automation use). Verify effective `TEMP` and trigger `EXECUTE`, object/DB/schema ownership and any externally managed grants. Owners alone do not cover non-owner service accounts. Do not guess beneficiaries from a username, or exclude dormant but required accounts. Review all role/database settings and existing app/default ACLs with the DBA; the tool inventories some settings by hash, not semantics.
3. Name every actual future DDL creator (including superuser or `SET ROLE` contexts used in migrations, upgrades or maintenance). Approve who may execute their future routines, including maintenance functions, or stop. Confirm that no other creator or later grant can re-open `PUBLIC EXECUTE`; no role-specific default limits arbitrary future grants. Unsupported shapes need a new reviewed variant plus a matched disposable restore rehearsal. Review extensions/system schema changes, roles, FDWs, pre-existing large objects/compat setting, and anything that makes the target unlike the verified stock surface.
4. Separately verify socket permissions/scope, peer UID mapping, HBA rule order including alternate DB/TCP rejection and no bypass via `trust`, cluster availability, restrictive SSH identity/launcher and no alternate shell/command/file transfer/forwarding, fixed read-only transaction and pinned installed code, and negative transport/DB tests with the same topology. Stock `PUBLIC CONNECT` can remain on other databases; ACLs here do not isolate them. Confirm after installation and over time that the reader cannot access raw SQL or a writable runtime. Only start a separate, explicitly authorized activation review after DBA and application smoke pass. Do not run a real Telegram smoke under this procedure.

## Commands (after separate authorization only)

Run as the independently verified local DBA OS identity. Use a persistent local operator-owned `0700` directory under trusted non-writable-to-others ancestors (not a shared `/tmp`), `0600` files, and immutable tool/interpreter paths. Replace all variables with reviewed, absolute/explicit values. Pin `--port` if it is not 5432.

```bash
# Bash; inventory is the only mode authorized by a read-only inspection window.
set -o noclobber
umask 077
acl=("$PYTHON" -I "$MANAGE_PY" --socket "$DB_SOCKET" --database "$DB_NAME" --user "$DBA_ROLE")
"${acl[@]}" inventory > "$PRIVATE/before.json"
```

Prepare a new, separately approved `plan.json` in that directory, using the exact `sha256` emitted in `before.json`:

```json
{
  "before": "<sha256 from inventory>",
  "release": "<externally verified release SHA>",
  "protected": ["<required owner or role>"],
  "excluded": { "<unused role>": "<reviewed reason>" },
  "future_execute": {
    "<actual creator>": ["<approved protected beneficiary>"]
  },
  "approval": "<authorized change window and evidence reference>"
}
```

Include the DBA and owners in `protected`; use an empty array when a future creator needs no non-owner beneficiaries. `release` and `approval` are operator attestations; the script cannot verify deploy markers, transport policy, backup, or change authorization. Sign off on the exact canonical JSON hash (not a hash of the whitespace-formatted file). For an existing trusted file, print the hash with:

```bash
"$PYTHON" -I -c 'import hashlib,json,sys; print(hashlib.sha256(json.dumps(json.load(open(sys.argv[1])),sort_keys=True,separators=(",",":"),ensure_ascii=True).encode()).hexdigest())' "$PRIVATE/plan.json"
```

Only during the approved write window, pass the independently reviewed hash, never one silently generated/adopted by the apply invocation:

```bash
"${acl[@]}" apply --plan "$PRIVATE/plan.json" --checkpoint "$PRIVATE/inverse.json" --authorize "$APPROVED_PLAN_HASH"
"${acl[@]}" inventory > "$PRIVATE/sealed.json"
```

`apply` refuses a mismatching inventory, verifies the exact ACL/role delta inside the transaction and publishes a new, fsynced, exclusive `0600` inverse **before** commit; an existing checkpoint never gets overwritten. Compare `sealed.json` with the inverse `after` hash, confirm sealed role/no sessions and verify the actual approved owner and non-owner service smoke from separate connections. Retain all evidence; the presence of an inverse does not prove commit. On abort, connection loss or mismatch, **do not automatically retry**: capture a new read-only inventory and compare the approved before and inverse after hashes. Before = the transaction is not in effect; after = reconcile as applied even if the client failed; neither = stop and escalate. A partial/invalid inverse is not authority for rollback.

### Rollback

Keep the relay paused and flag false. If a separately authorized activation occurred, first block admission, set the role back to NOLOGIN and independently verify zero reader sessions and no reader ownership or new grants. Re-enter the DBA freeze and take a fresh inventory. Normal rollback requires the exact sealed checkpoint hash and no reader sessions; it will not overwrite later ACL/default/object/role changes. If there is drift, keep access sealed and review an explicit new recovery; do not force rollback, delete objects, or restore an old dump over application data. Authorize the hash of `inverse.json` using the same canonical algorithm above, then:

```bash
"${acl[@]}" rollback --checkpoint "$PRIVATE/inverse.json" --authorize "$APPROVED_INVERSE_HASH"
"${acl[@]}" inventory > "$PRIVATE/restored.json"
```

The transaction revokes only the managed reader grants, drops the role without `DROP OWNED`, and reverses only the transferred grants/defaults. It must match the complete canonical before hash before commit and on fresh readback. A stock NULL ACL may become an explicit equivalent ACL; comparison normalizes the grantor/grantee/privilege/option, not catalog NULL storage. Verify actual runtime smoke again, leave feed off and retain artifacts. Once migrations or additional ACL changes are made, the old inverse is expected to stop rather than reverse them.

## Disposable full-schema verification

From `backend/`, using the repo venv and a local Docker daemon:

```bash
.venv/bin/python -B -u -m scripts.notice_reader_acl.rehearse
```

The harness reuses the existing full-schema fixture/build context, applies real Alembic as the peer-authenticated non-superuser owner, and adds synthetic operator and non-owner principals. Runtime containers have no external network or published ports and mount only the dedicated socket volume; the operator checkpoint lives in the operator container's tmpfs. Build-time dependency fetches may use public repositories. The harness uses no production config, contacts no production service, and invokes no messaging. Do not use its SQL fixtures on a persistent cluster.

**Verified on November 25, 2026, base `8739442`:** PostgreSQL 16.14 migrated to `e23d7b001` in the Docker rehearsal. Wrong approval, stale baseline and an existing inverse path stopped without ACL or reader changes. A synthetic non-owner retained TEMP and all 11 effective EXECUTE grants, its existing notice-column grant, and selected future EXECUTE; the app owner retained peer-authenticated DDL, TEMP and notice read/write. A sealed peer login was denied; a temporary isolated login read the three intended columns while eight unauthorized SQL paths failed with `42501`. Rollback refused login drift and replay, restored the exact canonical inventory and kept the non-owner smoke passing. No owned containers, volume or image tags remained (`e23-notice-rehearsal-0b325dc0e15a`).

A supplemental socket-only PostgreSQL 16.15 run at `e23d7b001` also restored byte-identical pre/post-rollback inventory. Both local topologies returned `25006` for `lo_create` in explicit READ ONLY; the rollback-only writable control succeeded and left zero large objects.
