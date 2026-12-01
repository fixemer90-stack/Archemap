"""Disposable production-template rehearsal on the local Linux Docker socket only."""

import argparse
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
sys.path.insert(0, str(ROOT / "backend"))
from scripts.notice_reader_acl.manage import digest, encode
from scripts.notice_reader_rehearsal.run import Rehearsal, migration_context

BASE = "postgres:16-alpine@sha256:16bc17c64a573ef34162af9298258d1aec548232985b33ed7b1eac33ba35c229"
DB = "notice_rehearsal"
APP = "notice_rehearsal_app"
READER = "archemap_hermes_notice"
FAKE_PASSWORD = "isolated-fixture-not-a-secret"
ADMIN = ("psql", "-XwAt", "-v", "ON_ERROR_STOP=1", "-U", "postgres", "-d", DB)
PG_SOCKET = "/run/notice-socket"
UNCHANGED_PG = "SHOW port; SHOW listen_addresses; SHOW unix_socket_permissions; SHOW unix_socket_group;"
RULES = """SELECT coalesce(json_agg(to_jsonb(r) - 'rule_number' - 'file_name' - 'line_number'
    ORDER BY rule_number), '[]') FROM pg_hba_file_rules r"""
MAPS = """SELECT coalesce(json_agg(to_jsonb(r) - 'map_number' - 'file_name' - 'line_number'
    ORDER BY map_number), '[]') FROM pg_ident_file_mappings r"""


class DeploymentRehearsal(Rehearsal):
    def docker(self, *args: str, data: str | None = None, timeout: int = 90, merge_stderr: bool = False) -> str:
        # Docker create/start can be slower than protocol operations, particularly on WSL.
        return super().docker(*args, data=data, timeout=timeout, merge_stderr=merge_stderr)

    def container(self, name: str, image: str, *options: str, entrypoint: str = "", args: tuple[str, ...] = ()) -> str:
        try:
            return super().container(name, image, *options, entrypoint=entrypoint, args=args)
        except RuntimeError:
            target = f"{self.prefix}-{name}"
            removal = ("rm", "-f", "-v", target)
            if removal not in self.cleanup and self.docker("ps", "-aq", "--filter", f"name=^/{target}$"):
                # The create request may have reached the daemon even when its client timed out.
                self.cleanup.append(removal)
            raise


def run(h, tools_base):
    build = h.scratch / "compose"
    build.mkdir()
    for name in ("project", "db-policy", "ssh-policy", "socket", "relay", "transport"):
        (build / name).mkdir(mode=0o755)
    project, policy, ssh, socket, relay = (build / n for n in ("project", "db-policy", "ssh-policy", "socket", "relay"))
    shutil.copyfile(ROOT / "docker-compose.prod.yml", project / "docker-compose.prod.yml")
    test_env = {"POSTGRES_USER": "postgres", "POSTGRES_DB": DB, "POSTGRES_PASSWORD": FAKE_PASSWORD}
    (project / ".env.production").write_text("".join(f"{k}={v}\n" for k, v in test_env.items()))
    (project / "isolated.yml").write_text(
        "services:\n  notice-ssh:\n    ports: !reset []\n"
        "networks:\n  default:\n    internal: true\n  notice-transport:\n    internal: true\n"
        "  edge: !override\n    internal: true\n"
    )
    placeholder = lambda role: f"example.invalid/{role}@sha256:" + "0" * 64
    settings = {
        "NOTICE_POSTGRES_IMAGE": placeholder("postgres"),
        "NOTICE_SSH_IMAGE": placeholder("reader"),
        "NOTICE_SOCKET_DIR": str(socket),
        "NOTICE_DB_POLICY_DIR": str(policy),
        "NOTICE_SSH_POLICY_DIR": str(ssh),
        "NOTICE_SSH_BIND_IP": "10.77.0.1",
    }
    settings_path = project / "template.env"

    def set_env():
        settings_path.write_text("".join(f"{k}={v}\n" for k, v in (test_env | settings).items()))

    set_env()
    command = [
        h.docker_bin,
        "--host",
        "unix:///var/run/docker.sock",
        "compose",
        "--project-directory",
        str(project),
        "--env-file",
        str(settings_path),
        "-p",
        h.prefix,
        "-f",
        str(project / "docker-compose.prod.yml"),
    ]
    addon = ["-f", str(HERE / "compose.socket.yml"), "-f", str(HERE / "compose.ssh.yml")]
    test = [*addon, "-f", str(project / "isolated.yml")]
    cleanup = False
    changed_ownership = False

    def compose(*args):
        result = subprocess.run(
            command + list(args), env=h.docker_env, capture_output=True, text=True, check=False, timeout=90
        )
        if result.returncode:
            raise RuntimeError(f"fixture Compose command failed: {result.stdout}{result.stderr}")
        return result.stdout.strip()

    def verify_render():
        before, after = project / "base.json", project / "reader.json"
        snippet = (HERE / "README.md").read_text().split("### Render and compare", 1)[1].split("```bash\n", 1)[1]
        result = subprocess.run(
            ["/bin/bash", "-ec", snippet.split("```", 1)[0]],
            env=h.docker_env
            | settings
            | {
                "DOCKER_HOST": "unix:///var/run/docker.sock",
                "RELEASE_DIR": str(project),
                "ACTIVE_ENV": str(settings_path),
                "PROJECT": h.prefix,
                "TEMPLATE": str(HERE),
                "PRIVATE": str(project),
            },
            check=False,
        )
        if result.returncode:
            rendered = json.loads(after.read_text())
            print(
                "Fixture only:",
                rendered["services"]["postgres"]["volumes"],
                rendered["services"]["notice-ssh"],
                rendered["networks"],
                flush=True,
            )
            raise RuntimeError("exact documented Compose render did not pass")
        args = [
            sys.executable,
            str(HERE / "check-compose.py"),
            str(before),
            str(after),
            str(socket),
            str(policy),
            str(ssh),
            settings["NOTICE_SSH_BIND_IP"],
        ]
        subprocess.run(args, check=True)
        changed = json.loads(after.read_text())
        changed["services"]["postgres"]["healthcheck"]["test"] = ["CMD", "true"]
        after.write_text(json.dumps(changed))
        drift = subprocess.run(args, capture_output=True, text=True, check=False)
        assert drift.returncode != 0 and "unrelated Compose" in drift.stderr, drift
        assert "notice-ssh" not in json.loads(compose(*addon, "config", "--format", "json"))["services"]
        print("PASS Compose healthcheck drift refused; SSH service profile defaults off", flush=True)

    def render(filename, **tokens):
        data = (HERE / filename).read_text()
        for key, value in tokens.items():
            data = data.replace(f"@{key}@", value)
        return data

    def image(role, *opts):
        context = build / "transport"
        tag = f"{h.prefix}:{role}"
        h.docker(
            "build",
            "-q",
            "-t",
            tag,
            "-f",
            str(context / f"deploy/notice-relay/Dockerfile.{role}"),
            *opts,
            str(context),
            timeout=600,
        )
        h.cleanup.append(("image", "rm", tag))
        return tag

    def pg(target, sql, *, user="70:70"):
        return h.exec(target, *ADMIN, user=user, data=sql)

    def must_deny(target, *args, match, **kwargs):
        try:
            h.exec(target, *args, **kwargs)
        except RuntimeError as exc:
            assert match in str(exc), exc
        else:
            raise AssertionError("unexpected access")

    verify_render()
    for path in (
        "backend/app/modules/analytics/hermes_notice_feed_reader.py",
        "backend/app/modules/analytics/operator_notice_feed.py",
        *(
            f"deploy/notice-relay/{name}"
            for name in (
                "Dockerfile.postgres",
                "Dockerfile.reader",
                "sshd_config",
                "reader-launch",
            )
        ),
    ):
        dest = build / "transport" / path
        dest.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / path, dest)
    # Build from a source allowlist, independent of CLI ignore-file support.
    pg_image = image("postgres", "--build-arg", f"POSTGRES_BASE={BASE}")
    reader_image = image("reader")
    migration_context(h.scratch / "migration")
    for name in ("manage.py", "inventory.sql"):
        shutil.copyfile(ROOT / "backend/scripts/notice_reader_acl" / name, h.scratch / "migration/scripts" / name)
    tools_mount = ()
    if tools_base:
        # Local dependency cache only: /app (including migrations and DBA tooling) is replaced by exact scratch source.
        if not re.fullmatch(r"sha256:[a-f0-9]{64}", tools_base):
            raise ValueError("tools base must be a verified local image ID")
        assert h.docker("image", "inspect", "--format", "{{.Id}}", tools_base) == tools_base
        tools_image = tools_base
        tools_mount = ("--mount", f"type=bind,source={h.scratch / 'migration'},target=/app,readonly")
    else:
        tools_image = h.image("tools", "Dockerfile", migration=True)
    for name in ("pg_hba.conf", "pg_ident.conf"):
        shutil.copyfile(HERE / name, policy / name)
    (policy / "reader_hba.conf").write_text(render("reader_hba.conf.in", DB=DB))
    (policy / "reader_ident.conf").write_text(render("reader_ident.conf.in", ADMIN="postgres"))
    shutil.copyfile(HERE / "enabled", ssh / "enabled")
    for d, key in ((ssh, "ssh_host_ed25519_key"), (relay, "relay"), (relay, "wrong")):
        subprocess.run(["/usr/bin/ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", str(d / key)], check=True)
    public = (relay / "relay.pub").read_text().strip()
    (ssh / "authorized_keys").write_text(
        f'from="127.0.0.1",restrict,command="/opt/notice-relay/reader-launch" {public}\n'
    )
    (relay / "known_hosts").write_text(f"[127.0.0.1]:2222 {(ssh / 'ssh_host_ed25519_key.pub').read_text()}")
    (relay / "wrong_hosts").write_text(f"[127.0.0.1]:2222 {(relay / 'wrong.pub').read_text()}")
    (relay / "adapter").write_text(
        render(
            "ssh-adapter.in",
            PRIVATE_IPV4="127.0.0.1",
            KEY_FILE="/run/control/relay",
            PIN_FILE="/run/control/known_hosts",
        )
    )
    (relay / "adapter").chmod(0o555)
    shutil.copyfile(ROOT / "backend/scripts/hermes_notice_receiver.py", relay / "hermes_notice_receiver.py")
    # Change ownership only inside this dedicated scratch directory, never any host-wide path.
    settings.update(NOTICE_POSTGRES_IMAGE=pg_image, NOTICE_SSH_IMAGE=reader_image)
    set_env()
    try:
        changed_ownership = True
        h.docker(
            "run",
            "--rm",
            "--network",
            "none",
            "-v",
            f"{socket}:/socket",
            "-v",
            f"{ssh}:/policy",
            "-v",
            f"{relay}:/relay",
            BASE,
            "sh",
            "-ec",
            "chown 70:47023 /socket; chmod 0750 /socket; "
            "chown 0:0 /policy /policy/*; chmod 0755 /policy; chmod 0600 /policy/ssh_host_ed25519_key; "
            "chmod 0644 /policy/authorized_keys /policy/enabled; "
            "chown -R 47023:47023 /relay",
        )
        cleanup = True
        # Initial PostgreSQL is the unmodified production base with one disposable persistent volume.
        baseline = project / "baseline.yml"
        baseline.write_text(
            f"services:\n  postgres:\n    image: {BASE}\n    environment:\n      POSTGRES_INITDB_ARGS: --no-sync\n"
            "networks:\n  default:\n    internal: true\n"
            "  edge: !override\n    internal: true\n"
        )
        original = ["-f", str(baseline)]
        compose(*original, "up", "-d", "--no-deps", "--wait", "postgres")
        db = compose(*original, "ps", "-q", "postgres")
        # WSL can stall disposable migration on per-file fsync; do not apply this to any real cluster.
        pg(db, "ALTER SYSTEM SET fsync = off;\nSELECT pg_reload_conf();\n")
        h.await_ready(
            lambda: h.exec(db, *ADMIN, "-c", "SELECT 1 / (current_setting('fsync') = 'off')::int", user="70:70")
        )
        old = json.loads(h.docker("inspect", db))[0]
        stock_rules, stock_maps = json.loads(pg(db, RULES)), json.loads(pg(db, MAPS))
        baseline_settings = pg(db, UNCHANGED_PG)
        cluster_identity = pg(db, "SELECT system_identifier FROM pg_control_system()")
        old_files = h.exec(
            db, "sha256sum", "/var/lib/postgresql/data/pg_hba.conf", "/var/lib/postgresql/data/pg_ident.conf"
        )
        pg(db, f"CREATE ROLE {APP} LOGIN PASSWORD '{FAKE_PASSWORD}'; ALTER DATABASE {DB} OWNER TO {APP};")
        app_net = next(iter(old["NetworkSettings"]["Networks"]))
        app = h.container(
            "tcp-app",
            tools_image,
            "--network",
            app_net,
            "--env",
            f"DATABASE_URL=postgresql+asyncpg://{APP}:{FAKE_PASSWORD}@postgres:5432/{DB}",
            "--env",
            "APP_ENV=development",
            *tools_mount,
            entrypoint="/bin/sleep",
            args=("infinity",),
        )
        print(h.exec(app, "alembic", "upgrade", "head", timeout=120, merge_stderr=True).splitlines()[-1], flush=True)
        assert pg(db, "SELECT version_num FROM public.alembic_version") == "e23d7b001"
        pg(db, (ROOT / "backend/scripts/notice_reader_rehearsal/seed.sql").read_text())

        def app_check():
            cmd = """import asyncio,asyncpg,os
async def main():
 c=await asyncpg.connect(os.environ['DATABASE_URL'].replace('+asyncpg',''))
 try:
  t=c.transaction()
  await t.start()
  await c.execute('CREATE TEMP TABLE probe (v integer); INSERT INTO probe VALUES (42)')
  print(tuple(await c.fetchrow('SELECT current_user, current_database(), inet_client_addr() IS NOT NULL, '
                              '(SELECT v FROM probe), (SELECT count(*) FROM public.business_operator_messages)')))
  await t.rollback()
 finally:
  await c.close()
asyncio.run(main())"""
            assert h.exec(app, "python", "-c", cmd) == (f"('{APP}', '{DB}', True, 42, 56)")

        app_check()
        compose(*test, "up", "-d", "--no-deps", "--wait", "postgres")
        db = compose(*test, "ps", "-q", "postgres")
        info = json.loads(h.docker("inspect", db))[0]
        assert db != old["Id"] and info["Config"]["Healthcheck"] == old["Config"]["Healthcheck"]
        assert not info["HostConfig"]["PortBindings"] and info["State"]["Health"]["Status"] == "healthy"
        assert pg(db, UNCHANGED_PG) == baseline_settings
        assert pg(db, "SELECT system_identifier FROM pg_control_system()") == cluster_identity
        assert h.exec(db, "stat", "-c", "%u:%g:%a", PG_SOCKET) == "70:47023:750"
        assert [m for m in info["Mounts"] if m["Destination"] == "/var/lib/postgresql/data"] == old["Mounts"]
        assert (
            h.exec(db, "sha256sum", "/var/lib/postgresql/data/pg_hba.conf", "/var/lib/postgresql/data/pg_ident.conf")
            == old_files
        )
        assert pg(db, "SHOW unix_socket_directories; SHOW hba_file; SHOW ident_file;").splitlines() == [
            "/var/run/postgresql,/run/notice-socket",
            "/etc/notice-policy/pg_hba.conf",
            "/etc/notice-policy/pg_ident.conf",
        ]
        rules, maps = json.loads(pg(db, RULES)), json.loads(pg(db, MAPS))
        assert rules[6:] == stock_rules and maps[2:] == stock_maps
        assert [
            (r["type"], r["database"], r["user_name"], r["auth_method"], r["options"], r["error"]) for r in rules[:6]
        ] == [
            ("local", [DB], [READER], "peer", ["map=e23_reader"], None),
            ("local", ["all"], [READER], "reject", None, None),
            ("local", ["replication"], ["all"], "reject", None, None),
            ("local", ["all"], ["all"], "peer", ["map=e23_existing_local"], None),
            ("host", ["all"], [READER], "reject", None, None),
            ("host", ["replication"], [READER], "reject", None, None),
        ], rules
        assert [(m["map_name"], m["sys_name"], m["pg_username"], m["error"]) for m in maps[:2]] == [
            ("e23_reader", "notice_reader", READER, None),
            ("e23_existing_local", "postgres", "postgres", None),
        ], maps
        app_check()
        print(
            "PASS original health, app TCP, live policy order/maps, persisted fixtures and original HBA/ident bytes",
            flush=True,
        )

        dba = h.container(
            "dba",
            tools_image,
            "--network",
            "none",
            "--user",
            "70:70",
            "--cap-drop",
            "ALL",
            "--mount",
            f"type=bind,source={socket},target={PG_SOCKET},readonly",
            "--tmpfs",
            "/run/control:mode=0700,uid=70,gid=70",
            *tools_mount,
            entrypoint="/bin/sleep",
            args=("infinity",),
        )
        acl = ("python", "-I", "/app/scripts/manage.py", "--socket", PG_SOCKET, "--database", DB, "--user", "postgres")
        inventory = lambda: json.loads(h.exec(dba, *acl, "inventory", timeout=40))
        before = inventory()
        plan = {
            "before": before["sha256"],
            "release": "212fddf",
            "protected": ["postgres", APP],
            "excluded": {},
            "future_execute": {APP: []},
            "approval": "disposable fixture only",
        }
        h.exec(dba, "sh", "-ec", "umask 077; set -C; cat > /run/control/plan", data=encode(plan).decode())
        applied = json.loads(
            h.exec(
                dba,
                *acl,
                "apply",
                "--plan",
                "/run/control/plan",
                "--checkpoint",
                "/run/control/inverse",
                "--authorize",
                digest(plan),
                timeout=40,
            )
        )
        sealed = inventory()
        inverse = json.loads(h.exec(dba, "cat", "/run/control/inverse"))
        assert applied == {"action": "apply", "sha256": sealed["sha256"]}
        assert sealed["sha256"] == inverse["after"]
        app_check()

        compose(*test, "--profile", "notice-relay", "up", "-d", "--no-deps", "notice-ssh")
        server = compose(*test, "--profile", "notice-relay", "ps", "-q", "notice-ssh")
        daemon = ("/usr/sbin/sshd", "-f", "/opt/notice-relay/sshd_config")
        h.await_ready(lambda: h.exec(server, *daemon, "-t"))
        effective = h.exec(server, *daemon, "-T", "-C", "user=notice_reader,host=localhost,addr=127.0.0.1").splitlines()
        for line in (
            "authenticationmethods publickey",
            "forcecommand /opt/notice-relay/reader-launch",
            "authorizedkeysfile /etc/notice-relay/authorized_keys",
            "passwordauthentication no",
            "kbdinteractiveauthentication no",
            "permittty no",
            "disableforwarding yes",
            "permituserrc no",
            "permituserenvironment no",
            "maxsessions 1",
            "usepam no",
        ):
            assert line in effective, line
        state = json.loads(h.docker("inspect", server))[0]
        assert len(state["NetworkSettings"]["Networks"]) == 1 and app_net not in state["NetworkSettings"]["Networks"]
        assert not state["HostConfig"]["PortBindings"] and state["HostConfig"]["ReadonlyRootfs"]
        assert {m["Destination"]: m["RW"] for m in state["Mounts"]} == {PG_SOCKET: False, "/etc/notice-relay": False}
        assert h.exec(server, "stat", "-c", "%u:%g:%a", PG_SOCKET) == "70:47023:750"
        h.exec(
            server,
            "sh",
            "-ec",
            "test ! -S /var/run/docker.sock; test ! -d /var/lib/postgresql/data; "
            "test ! -r /etc/notice-relay/ssh_host_ed25519_key; ! command -v psql",
            user="47023:47023",
        )
        client = h.container(
            "relay",
            reader_image,
            "--network",
            f"container:{server}",
            "--user",
            "47023:47023",
            "--cap-drop",
            "ALL",
            "--mount",
            f"type=bind,source={relay},target=/run/control,readonly",
            entrypoint="/bin/sleep",
            args=("infinity",),
        )
        activation = (datetime.now(UTC) - timedelta(minutes=8)).isoformat()
        request = json.dumps({"active_since": activation, "limit": 50, "cursor": None})
        adapter = "/run/control/adapter"
        try:
            assert json.loads(h.exec(client, adapter, data=request, timeout=5))["status"] == "disabled"
        except RuntimeError:
            print(h.docker("logs", server, merge_stderr=True), file=sys.stderr)
            raise

        def config(name, content):
            h.docker(
                "run",
                "--rm",
                "--network",
                "none",
                "-i",
                "-v",
                f"{ssh}:/policy",
                BASE,
                "sh",
                "-ec",
                'umask 022; cat > "/policy/$1.next"; mv "/policy/$1.next" "/policy/$1"',
                "--",
                name,
                data=content + "\n",
            )

        config("active_since", activation)
        config("database", DB)
        config("enabled", "true")
        must_deny(client, adapter, data=request, match="failed (2)")
        pg(db, f"ALTER ROLE {READER} LOGIN")
        window = """from datetime import datetime; from pathlib import Path; import sys
from hermes_notice_receiver import LocalFeedReader,_read_window
rows=_read_window(LocalFeedReader(Path('/run/control/adapter')),datetime.fromisoformat(sys.argv[1])); assert rows is not None and len(rows)==52
print(len(rows))"""
        start = time.monotonic()
        assert (
            h.exec(
                client,
                "python",
                "-B",
                "-c",
                "import sys; sys.path.insert(0, '/run/control');\n" + window,
                activation,
                timeout=12,
            )
            == "52"
        )
        print(f"PASS exact pinned adapter / real receiver: 52 notices in {time.monotonic() - start:.2f}s", flush=True)

        def ssh_fail(match, *extra, key="relay", pins="known_hosts", tail=()):
            must_deny(
                client,
                "ssh",
                "-F",
                "/dev/null",
                "-T",
                "-p",
                "2222",
                "-oBatchMode=yes",
                "-oIdentitiesOnly=yes",
                "-oStrictHostKeyChecking=yes",
                "-oGlobalKnownHostsFile=/dev/null",
                "-oUpdateHostKeys=no",
                f"-oUserKnownHostsFile=/run/control/{pins}",
                "-i",
                f"/run/control/{key}",
                *extra,
                "notice_reader@127.0.0.1",
                *tail,
                data=request,
                match=match,
                timeout=5,
            )

        ssh_fail("Permission denied", key="wrong")
        ssh_fail("Permission denied", "-b", "127.0.0.2")
        ssh_fail("Host key verification failed", pins="wrong_hosts")
        ssh_fail("failed (2)", tail=("/bin/sh",))
        ssh_fail("subsystem request failed", "-s", tail=("sftp",))
        ssh_fail("PTY allocation request failed", "-tt")
        ssh_fail("administratively prohibited", "-W", "127.0.0.1:2222")
        ssh_fail(
            "remote port forwarding failed", "-N", "-oExitOnForwardFailure=yes", "-R", "/run/control/fwd:127.0.0.1:2222"
        )
        reader = ("psql", "-XwAt", "-h", PG_SOCKET, "-v", "ON_ERROR_STOP=1")
        for username, database, reason in (
            ("postgres", DB, "Peer authentication failed"),
            (APP, DB, "Peer authentication failed"),
            (READER, "postgres", "rejects connection"),
        ):
            must_deny(db, *reader, "-U", username, "-d", database, "-c", "SELECT 1", user="47023:47023", match=reason)
        must_deny(db, *reader, "-h", "127.0.0.1", "-U", READER, "-d", DB, "-c", "SELECT 1", match="rejects connection")
        must_deny(
            db,
            *reader,
            "-U",
            READER,
            "-d",
            DB,
            "-c",
            "SELECT payload FROM public.business_operator_messages",
            user="47023:47023",
            match="permission denied",
        )
        must_deny(
            db, *reader, "-U", READER, "-d", DB, "-c", "SELECT 1", user="70:70", match="Peer authentication failed"
        )
        print(
            "PASS restricted SSH (wrong key/pin, shell, subsystem, PTY, forwards) and local/TCP DB authorization denials",
            flush=True,
        )
        compose(*test, "stop", "postgres")
        must_deny(client, adapter, match="failed (2)", data=request, timeout=5)
        config("enabled", "false")
        assert json.loads(h.exec(client, adapter, data=request, timeout=5))["status"] == "disabled"
        print("PASS bounded outage and disabled even with PostgreSQL stopped", flush=True)
        compose(*test, "start", "postgres")
        h.await_ready(lambda: pg(db, "SELECT 1"))
        # Black out SSH before restoring the exact sealed ACL checkpoint.
        h.docker("rm", "-f", client)
        h.cleanup.remove(("rm", "-f", "-v", client))
        compose(*test, "--profile", "notice-relay", "rm", "-sf", "notice-ssh")
        pg(db, f"ALTER ROLE {READER} NOLOGIN")
        assert inventory() == sealed
        h.exec(
            dba, *acl, "rollback", "--checkpoint", "/run/control/inverse", "--authorize", digest(inverse), timeout=40
        )
        assert inventory() == before
        compose(*original, "up", "-d", "--no-deps", "--wait", "postgres")
        db = compose(*original, "ps", "-q", "postgres")
        rollback = json.loads(h.docker("inspect", db))[0]
        assert rollback["Mounts"] == old["Mounts"] and rollback["Config"]["Healthcheck"] == old["Config"]["Healthcheck"]
        assert json.loads(pg(db, RULES)) == stock_rules and json.loads(pg(db, MAPS)) == stock_maps
        assert pg(db, UNCHANGED_PG) == baseline_settings
        assert pg(db, "SELECT system_identifier FROM pg_control_system()") == cluster_identity
        app_check()
        print(
            "PASS sealed ACL inverse plus Compose rollback restored original mounted topology, config and app TCP",
            flush=True,
        )
    finally:
        # Remove app/probe containers before Compose removes their networks and volume.
        for item in list(reversed(h.cleanup)):
            if item[0] == "rm":
                h.docker(*item)
                h.cleanup.remove(item)
        if cleanup:
            compose(*test, "--profile", "notice-relay", "down", "--volumes", "--remove-orphans")
        if changed_ownership:
            h.docker(
                "run",
                "--rm",
                "--network",
                "none",
                "-v",
                f"{socket}:/socket",
                "-v",
                f"{ssh}:/policy",
                "-v",
                f"{relay}:/relay",
                BASE,
                "chown",
                "-R",
                f"{os.getuid()}:{os.getgid()}",
                "/socket",
                "/policy",
                "/relay",
            )
        assert not h.docker("network", "ls", "-q", "--filter", f"name={h.prefix}")


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("assertions must be enabled")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("compose_plugin", nargs="?", type=Path)
    parser.add_argument(
        "--local-tools-image-id", help="approved local backend dependency image (verified image ID only)"
    )
    options = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="e23-deploy-") as tmp:
        rehearsal = DeploymentRehearsal(Path(tmp))
        # Docker CLI plugin discovery is scoped to the supplied private HOME.
        if options.compose_plugin:
            plugin = Path(tmp) / "cli-plugins"
            plugin.mkdir()
            (plugin / "docker-compose").symlink_to(options.compose_plugin.resolve(strict=True))
        try:
            run(rehearsal, options.local_tools_image_id)
        finally:
            rehearsal.close()
