"""Fail closed on an unexpected Compose change; never print rendered secrets."""

import json
import re
import sys
from ipaddress import IPv4Address, ip_address
from pathlib import Path


class Drift(ValueError):
    pass


def require(condition: object, problem: str) -> None:
    if not condition:
        raise Drift(problem)


def bind(target: str, readonly: bool) -> dict:
    return {
        "type": "bind",
        "source": str(Path(target).resolve()),
        "read_only": readonly,
        "bind": {"create_host_path": False},
    }


def check(base: dict, candidate: dict, socket: str, db_policy: str, ssh_policy: str, address: str) -> None:
    for path in (socket, db_policy, ssh_policy):
        require(
            Path(path).is_absolute() and str(Path(path).resolve()) == path, "bind paths must be absolute and canonical"
        )
    paths = tuple(Path(p) for p in (socket, db_policy, ssh_policy))
    require(
        not any(a == b or a in b.parents for a in paths for b in paths if a is not b),
        "bind source paths overlap",
    )
    ip = ip_address(address)
    require(
        isinstance(ip, IPv4Address) and not (ip.is_global or ip.is_unspecified or ip.is_multicast or ip.is_loopback),
        "SSH must bind a private VPN IPv4 address",
    )
    existing = base["services"]["postgres"]
    db = candidate["services"]["postgres"]
    ssh = candidate["services"].pop("notice-ssh")
    require(not existing.get("ports") and not db.get("ports"), "unexpected published PostgreSQL port")
    require(not existing.get("command") and not existing.get("entrypoint"), "baseline PostgreSQL startup drift")
    for service in (db, ssh):
        require(re.fullmatch(r"[^\s]+@sha256:[a-f0-9]{64}", service["image"]), "image must be digest-pinned")
    require(
        db.pop("command")
        == [
            "postgres",
            "-c",
            "unix_socket_directories=/var/run/postgresql,/run/notice-socket",
            "-c",
            "hba_file=/etc/notice-policy/pg_hba.conf",
            "-c",
            "ident_file=/etc/notice-policy/pg_ident.conf",
        ],
        "unexpected PostgreSQL command",
    )
    if "command" in existing:
        db["command"] = existing["command"]
    db["image"] = existing["image"]
    for svc, sources in (
        (db, {"/run/notice-socket": bind(socket, False), "/etc/notice-policy": bind(db_policy, True)}),
        (ssh, {"/run/notice-socket": bind(socket, True), "/etc/notice-relay": bind(ssh_policy, True)}),
    ):
        retained = []
        for mount in svc["volumes"]:
            target = mount.pop("target")
            if target in sources:
                mount.setdefault("read_only", False)
                # Compose omits explicitly false bind options in some V2 versions.
                mount.setdefault("bind", {}).setdefault("create_host_path", False)
                require(mount == sources.pop(target), "unexpected bind options")
            else:
                mount["target"] = target
                retained.append(mount)
        require(not sources, "missing expected bind")
        svc["volumes"] = retained
    require(not ssh.pop("volumes"), "unexpected reader mount")
    require(
        ssh.pop("ports")
        == [{"mode": "ingress", "host_ip": address, "target": 2222, "published": "2222", "protocol": "tcp"}],
        "unexpected SSH publication",
    )
    ssh.pop("image")
    for option in ("command", "entrypoint"):
        require(ssh.pop(option, None) is None, "unexpected SSH startup override")
    require(
        ssh
        == {
            "profiles": ["notice-relay"],
            "networks": {"notice-transport": None},
            "restart": "unless-stopped",
            "read_only": True,
            "security_opt": ["no-new-privileges:true"],
            "pids_limit": 32,
            "mem_limit": "268435456",
            "cpus": 1,
            "tmpfs": ["/run/sshd:mode=0755,nosuid,nodev,noexec,size=1m"],
        },
        "unexpected reader configuration",
    )
    transport = candidate["networks"].pop("notice-transport")
    if transport.get("ipam") == {}:
        transport.pop("ipam")
    require(transport == {"name": candidate["name"] + "_notice-transport"}, "unexpected SSH network options")
    require(candidate == base, "unrelated Compose configuration changed")


if __name__ == "__main__":
    try:
        before, after, *values = sys.argv[1:]
        check(json.loads(Path(before).read_text()), json.loads(Path(after).read_text()), *values)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        # Validation messages are fixed; parsing/type errors may expose input, so do not print them.
        reason = exc.args[0] if isinstance(exc, Drift) else "invalid input or missing configuration"
        raise SystemExit(f"STOP: {reason}") from None
    print("PASS: only reviewed Compose changes; existing health check, networks, and app configuration retained")
