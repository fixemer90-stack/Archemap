"""Local Docker-only E23.S07 deployment rehearsal; never loads project environment files."""

import argparse
import json
import os
import shutil
import subprocess
import tempfile
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

HERE = Path(__file__).resolve().parent
BACKEND = HERE.parents[1]
ENGINE = "unix:///var/run/docker.sock"
UID = "47023:47023"
CONTROL = "/run/control"
PSQL = ("psql", "-X", "-w", "-h", "/notice-socket", "-d", "postgres", "-v", "ON_ERROR_STOP=1")
APP = "notice_rehearsal_app"
READER = "archemap_hermes_notice"
DB = "notice_rehearsal"


class Rehearsal:
    def __init__(self, scratch: Path) -> None:
        self.prefix = "e23-notice-rehearsal-" + uuid.uuid4().hex[:12]
        self.scratch = scratch
        self.docker_env = {"PATH": os.defpath, "HOME": str(scratch), "DOCKER_CONFIG": str(scratch)}
        docker_bin = shutil.which("docker", path=os.defpath)
        if not docker_bin:
            raise RuntimeError("A local Docker CLI on the system PATH is required")
        self.docker_bin = docker_bin
        self.cleanup: list[tuple[str, ...]] = []
        self.volume = f"{self.prefix}-socket"
        self.activation = ""

    def docker(self, *args: str, data: str | None = None, timeout: int = 20, merge_stderr: bool = False) -> str:
        # All argv come from this harness; no externally chosen endpoint or shell.
        try:
            result = subprocess.run(  # noqa: S603
                [self.docker_bin, "--host", ENGINE, *args],
                input=data,
                text=True,
                capture_output=True,
                timeout=timeout,
                env=self.docker_env,
                check=False,
            )
        except subprocess.TimeoutExpired as exc:
            messages = b"\n".join((exc.stdout or b"", exc.stderr or b"")).decode(errors="replace")
            raise RuntimeError(f"docker {args[:3]} timed out after {timeout}s:\n{messages}") from exc
        if result.returncode:
            raise RuntimeError(f"docker {args[:3]} failed ({result.returncode}):\n{result.stdout}{result.stderr}")
        return (result.stdout + (result.stderr if merge_stderr else "")).strip()

    def image(self, name: str, dockerfile: str, target: str | None = None, *, migration: bool = False) -> str:
        tag = f"{self.prefix}:{name}"
        options = ("--target", target) if target else ()
        context = self.scratch / ("migration" if migration else "transport")
        self.docker(
            "build",
            "--force-rm",
            "--tag",
            tag,
            "-f",
            str(context / dockerfile),
            *options,
            str(context),
            timeout=600,
        )
        self.cleanup.append(("image", "rm", tag))
        return self.docker("image", "inspect", "--format", "{{.Id}}", tag)

    def container(self, name: str, image: str, *options: str, entrypoint: str = "", args: tuple[str, ...] = ()) -> str:
        target = f"{self.prefix}-{name}"
        entry = ("--entrypoint", entrypoint) if entrypoint else ()
        self.docker(
            "create",
            "--name",
            target,
            "--read-only",
            "--pids-limit",
            "64",
            "--security-opt",
            "no-new-privileges",
            *options,
            *entry,
            image,
            *args,
        )
        self.cleanup.append(("rm", "-f", "-v", target))
        self.docker("start", target)
        return target

    def exec(
        self,
        target: str,
        *args: str,
        user: str | None = None,
        data: str | None = None,
        timeout: int = 20,
        merge_stderr: bool = False,
    ) -> str:
        opts = ("--user", user) if user else ()
        return self.docker("exec", "-i", *opts, target, *args, data=data, timeout=timeout, merge_stderr=merge_stderr)

    def await_ready(self, fn: Callable[[], str]) -> str:
        deadline = time.monotonic() + 15
        while True:
            try:
                return fn()
            except RuntimeError:
                if time.monotonic() >= deadline:
                    raise
                time.sleep(0.2)

    def audit_container(self, target: str, mode: str, socket_writable: bool | None) -> None:
        (info,) = json.loads(self.docker("inspect", target))
        host = info["HostConfig"]
        assert host["NetworkMode"] == mode and not host["PortBindings"]
        assert not any((info["NetworkSettings"]["Ports"] or {}).values())
        assert not host["Privileged"] and host["ReadonlyRootfs"]
        mounts = [x for x in info["Mounts"] if x["Type"] != "tmpfs"]
        if socket_writable is None:
            assert not mounts
        else:
            (mount,) = mounts
            assert (mount["Name"], mount["Destination"], mount["RW"]) == (
                self.volume,
                "/notice-socket",
                socket_writable,
            )

    def mount(self, *, readonly: bool) -> str:
        return f"type=volume,source={self.volume},target=/notice-socket,volume-nocopy" + (
            ",readonly" if readonly else ""
        )

    def control_file(self, target: str, name: str, content: str, *, user: str | None = None) -> None:
        self.exec(target, "/bin/sh", "-ec", 'umask 022; cat > "$1"', "--", f"{CONTROL}/{name}", user=user, data=content)

    def setup_ssh(self, image: str) -> tuple[str, str]:
        server = self.container(
            "ssh",
            image,
            "--network",
            "none",
            "--mount",
            self.mount(readonly=True),
            "--tmpfs",
            f"{CONTROL}:nosuid,nodev,noexec,mode=0755",
            "--tmpfs",
            "/run/sshd:nosuid,nodev,noexec,mode=0755",
            entrypoint="/bin/sleep",
            args=("infinity",),
        )
        namespace = "container:" + self.docker("inspect", "--format", "{{.Id}}", server)
        relay = self.container(
            "relay",
            image,
            "--network",
            namespace,
            "--user",
            UID,
            "--cap-drop",
            "ALL",
            "--tmpfs",
            f"{CONTROL}:nosuid,nodev,noexec,uid=47023,gid=47023,mode=0700",
            entrypoint="/bin/sleep",
            args=("infinity",),
        )
        self.audit_container(server, "none", False)
        self.audit_container(relay, namespace, None)
        self.control_file(server, "activation", self.activation)
        self.control_file(relay, "activation", self.activation, user=UID)
        self.exec(server, "ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", f"{CONTROL}/host")
        for key in ("relay", "wrong"):
            self.exec(relay, "ssh-keygen", "-q", "-t", "ed25519", "-N", "", "-f", f"{CONTROL}/{key}")
        relay_public = self.exec(relay, "cat", f"{CONTROL}/relay.pub")
        self.control_file(server, "authorized_keys", f'restrict,command="/rehearsal/reader-launch" {relay_public}\n')
        host_public = self.exec(server, "cat", f"{CONTROL}/host.pub")
        wrong_public = self.exec(relay, "cat", f"{CONTROL}/wrong.pub")
        self.control_file(relay, "known_hosts", f"[127.0.0.1]:2222 {host_public}\n", user=UID)
        self.control_file(relay, "wrong_hosts", f"[127.0.0.1]:2222 {wrong_public}\n", user=UID)
        self.exec(server, "/usr/sbin/sshd", "-t", "-f", "/rehearsal/sshd_config")
        self.exec(server, "/usr/sbin/sshd", "-f", "/rehearsal/sshd_config")
        return server, relay

    def full_schema(self, db: str, image: str) -> None:
        self.exec(db, *PSQL, user="postgres", data=(HERE / "full-schema-setup.sql").read_text())
        migrator = self.container(
            "migration",
            image,
            "--network",
            "none",
            "--mount",
            self.mount(readonly=True),
            "--user",
            "47025:47023",
            "--cap-drop",
            "ALL",
            entrypoint="/bin/sleep",
            args=("infinity",),
        )
        self.audit_container(migrator, "none", False)
        command = ("/usr/bin/env", "-i", "/usr/local/bin/python", "-B", "-m", "scripts.full_migrate")
        migration_log = self.exec(migrator, *command, "migrate", timeout=120, merge_stderr=True)
        head, *migration_lines = migration_log.splitlines()
        print("\n".join(migration_lines))
        sql = (*PSQL, "-d", DB)
        assert self.exec(db, *sql, "-Atc", "SELECT version_num FROM public.alembic_version", user="postgres") == head
        print(f"PASS pristine database migrated as non-superuser app owner to actual single Alembic head {head}")

        def census(role: str) -> dict[str, Any]:
            result = self.exec(
                db,
                *sql,
                "-At",
                "-v",
                f"role={role}",
                "-f",
                "-",
                user="postgres",
                data=(HERE / "full-schema-census.sql").read_text(),
            )
            return cast(dict[str, Any], json.loads(result))

        raw = census(READER)
        assert not any(raw["unsupported"].values()), raw["unsupported"]
        print(f"BASELINE reader effective ACLs (before direct grants/lockdown): {json.dumps(raw['privileges'])}")
        app_before = census(APP)
        self.exec(db, *sql, user="postgres", data=(HERE / "full-schema-acl.sql").read_text())
        locked = census(READER)
        expected = {
            ("database", DB, "CONNECT"),
            ("schema", "public", "USAGE"),
            *(("column", f"business_operator_messages.{col}", "SELECT") for col in ("created_at", "code", "kind")),
        }
        assert {tuple(entry) for entry in locked["privileges"]} == expected, locked
        assert census(APP) == app_before, "app effective privileges changed"
        inventory = {k: v for k, v in locked.items() if k != "privileges"}
        print(f"PASS full application ACL census: {json.dumps(inventory)}; app owner ACLs unchanged")
        print(f"PASS reader exact allowlist: {json.dumps(locked['privileges'])}")
        print(self.exec(migrator, *command, "app-check"))

    def run(self, *, ssh: bool, full_schema: bool) -> None:
        db_image = self.image("db", "Dockerfile.postgres")
        reader_image = self.image("reader", "Dockerfile.reader", "ssh" if ssh else "reader")
        migration_image = self.image("migration", "Dockerfile", migration=True) if full_schema else None
        self.docker("volume", "create", "--label", f"e23.notice-rehearsal={self.prefix}", self.volume)
        self.cleanup.append(("volume", "rm", self.volume))
        db = self.container(
            "db",
            db_image,
            "--network",
            "none",
            "--mount",
            self.mount(readonly=False),
            "--tmpfs",
            "/var/lib/postgresql/data:nosuid,nodev,noexec,size=192m",
        )
        # Start the activation clock after builds, independent of registry latency.
        self.activation = (datetime.now(UTC) - timedelta(hours=1)).isoformat() + "\n"
        try:
            self.await_ready(lambda: self.exec(db, *PSQL, "-Atc", "SELECT 1", user="postgres"))
        except RuntimeError:
            print(self.docker("logs", db, merge_stderr=True))
            raise
        self.audit_container(db, "none", True)
        if migration_image:
            self.full_schema(db, migration_image)
        else:
            self.exec(db, *PSQL, user="postgres", data=(HERE / "fixture.sql").read_text())
        self.exec(db, *PSQL, "-d", DB, user="postgres", data=(HERE / "seed.sql").read_text())
        assert "notice_peer:x:47023:47023:" in self.exec(db, "grep", "^notice_peer:", "/etc/passwd")
        settings_sql = """
            SELECT current_setting('listen_addresses') = ''
               AND current_setting('hba_file') = '/rehearsal/pg_hba.conf'
               AND NOT EXISTS (SELECT FROM pg_hba_file_rules WHERE error IS NOT NULL)
               AND NOT EXISTS (SELECT FROM pg_ident_file_mappings WHERE error IS NOT NULL)
               AND EXISTS (SELECT FROM pg_authid WHERE rolname = 'archemap_hermes_notice' AND rolpassword IS NULL)
               AND NOT EXISTS (SELECT FROM pg_shdepend WHERE refclassid = 'pg_authid'::regclass
                   AND refobjid = 'archemap_hermes_notice'::regrole AND deptype = 'o');
        """
        assert self.exec(db, *PSQL, "-Atc", settings_sql, user="postgres") == "t"
        version = self.exec(db, *PSQL, "-Atc", "SHOW server_version", user="postgres")
        # Set the reader user at creation. The admin exec only writes synthetic activation.
        reader = self.container(
            "reader",
            reader_image,
            "--network",
            "none",
            "--mount",
            self.mount(readonly=True),
            "--user",
            UID,
            "--cap-drop",
            "ALL",
            "--tmpfs",
            f"{CONTROL}:nosuid,nodev,noexec,mode=0755",
            entrypoint="/bin/sleep",
            args=("infinity",),
        )
        self.audit_container(reader, "none", False)
        self.control_file(reader, "activation", self.activation, user="0:0")
        probe = ("/usr/local/bin/python", "/rehearsal/probe.py")
        print(
            f"PASS PostgreSQL {version}; TCP listener disabled; database image {db_image}; reader image {reader_image}"
        )
        print(self.exec(reader, *probe, "pages"))
        logs = self.docker("logs", db, merge_stderr=True)
        for statement in ("SET TRANSACTION READ ONLY", "SET LOCAL statement_timeout = '2s'"):
            assert (
                sum(
                    line.startswith("archemap_hermes_notice LOG:") and f": {statement}" in line
                    for line in logs.splitlines()
                )
                >= 2
            ), statement
        print("PASS PostgreSQL observed the reader's explicit READ ONLY and 2s statement timeout on both pages")
        print(self.exec(reader, *probe, "full-permissions" if full_schema else "permissions"))
        print(self.exec(reader, *probe, "wrong-uid", user="47024:47023"))
        print(self.exec(reader, *probe, "outside-group", user="47024:47024"))
        relay = None
        if ssh:
            server, relay = self.setup_ssh(reader_image)
            print(self.exec(relay, "/usr/local/bin/python", "/rehearsal/ssh_probe.py"))
            print(self.exec(server, "dpkg-query", "-W", "openssh-server"))
        self.docker("stop", "-t", "3", db)
        print(self.exec(reader, *probe, "outage"))
        if relay is not None:
            print(self.exec(relay, "/usr/local/bin/python", "/rehearsal/ssh_probe.py", "outage"))

    def close(self) -> None:
        errors = []
        for args in reversed(self.cleanup):
            try:
                self.docker(*args)
            except RuntimeError as exc:
                errors.append(str(exc))
        if errors:
            raise RuntimeError("rehearsal cleanup failed:\n" + "\n".join(errors))
        leftovers = self.docker("ps", "-aq", "--filter", f"name={self.prefix}")
        volumes = self.docker("volume", "ls", "-q", "--filter", f"name={self.prefix}")
        images = self.docker("images", "-q", self.prefix)
        assert not (leftovers or volumes or images)
        print(f"PASS cleanup: no owned containers, socket volume or image tags ({self.prefix})")


def migration_context(context: Path) -> None:
    """Use the real Alembic/app source but never copy dotenv, local data or the project build context."""
    context.mkdir()
    for name in ("Dockerfile", "pyproject.toml", "alembic.ini"):
        shutil.copyfile(BACKEND / name, context / name)
    for directory, suffixes in (
        ("alembic", {".py"}),
        ("app", {".py", ".html"}),
        ("workers", {".py"}),
        ("rules", {".yaml"}),
    ):
        for root, dirs, files in os.walk(BACKEND / directory):
            dirs[:] = [d for d in dirs if not d.startswith((".", "__"))]
            for name in files:
                source = Path(root) / name
                if source.suffix in suffixes and not source.is_symlink() and not name.startswith("."):
                    destination = context / source.relative_to(BACKEND)
                    destination.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(source, destination)
    (context / "scripts").mkdir()
    shutil.copyfile(HERE / "full_migrate.py", context / "scripts/full_migrate.py")


def main() -> None:
    if not __debug__:
        raise SystemExit("Run without Python optimization; rehearsal assertions must be active")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ssh", action="store_true", help="also build OpenSSH and verify restricted, pinned loopback")
    parser.add_argument("--full-schema", action="store_true", help="migrate a fresh database and census effective ACLs")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(prefix="e23-reader-") as directory:
        scratch = Path(directory)
        transport = scratch / "transport"
        transport.mkdir()
        # Explicit allowlist: no repo build context, Compose dotenv, app config, or credentials.
        for name in (
            "Dockerfile.postgres",
            "Dockerfile.reader",
            "db-entrypoint",
            "pg_hba.conf",
            "pg_ident.conf",
            "reader-launch",
            "probe.py",
            "ssh_probe.py",
            "ssh-adapter",
            "sshd_config",
        ):
            shutil.copyfile(HERE / name, transport / name)
        if args.full_schema:
            migration_context(scratch / "migration")
            hba = transport / "pg_hba.conf"
            hba.write_text("local notice_rehearsal notice_rehearsal_app peer map=app_uid\n" + hba.read_text())
            ident = transport / "pg_ident.conf"
            ident.write_text(ident.read_text() + "\napp_uid notice_migrator notice_rehearsal_app\n")
        analytics = Path("app/modules/analytics")
        (transport / analytics).mkdir(parents=True)
        for name in ("operator_notice_feed.py", "hermes_notice_feed_reader.py"):
            shutil.copyfile(BACKEND / analytics / name, transport / analytics / name)
        (transport / "scripts").mkdir()
        shutil.copyfile(BACKEND / "scripts/hermes_notice_receiver.py", transport / "scripts/hermes_notice_receiver.py")
        rehearsal = Rehearsal(scratch)
        try:
            rehearsal.run(ssh=args.ssh, full_schema=args.full_schema)
        finally:
            rehearsal.close()


if __name__ == "__main__":
    main()
