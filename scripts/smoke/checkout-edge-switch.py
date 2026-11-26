#!/usr/bin/env python3
"""Run the production Caddyfile's routing rules locally against a stub upstream."""

import http.client
import json
import os
import socket
import subprocess
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
CHECKOUT_PATHS = ("/api/v1/payments", "/api/v1/subscriptions/checkout")
DENIED = {"detail": "New checkout is temporarily unavailable", "code": "checkout_disabled"}


def run(*args: str, env: dict[str, str] | None = None) -> str:
    # Only fixed Docker/Caddy commands and disposable paths are passed by this script.
    result = subprocess.run(args, text=True, timeout=15, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)  # noqa: S603
    if result.returncode:
        raise RuntimeError(f"{args[0]} {args[1]} failed: {result.stdout}")
    return result.stdout


def free_port() -> int:
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def probe(port: int, method: str, path: str) -> tuple[int, str | None, str]:
    connection = http.client.HTTPConnection("127.0.0.1", port, timeout=3)
    try:
        connection.request(method, path, body=b"" if method == "POST" else None)
        response = connection.getresponse()
        return response.status, response.getheader("Content-Type"), response.read().decode()
    finally:
        connection.close()


def exercise(work: Path, binary: Path, log: Path) -> None:
    edge, upstream, frontend, staging, admin = [free_port() for _ in range(5)]
    assert len({edge, upstream, frontend, staging, admin}) == 5
    # Rewrite only addresses, and give the disposable admin listener its own port.
    config = (ROOT / "deploy/Caddyfile").read_text()
    for old, new in (
        ("{\n  email", f"{{\n  admin 127.0.0.1:{admin}\n  email"),
        ("astrotype.ru, www.astrotype.ru {", f"http://127.0.0.1:{edge} {{"),
        ("\nstaging.astrotype.ru {", f"\nhttp://127.0.0.1:{staging} {{"),
        ("backend:8000", f"127.0.0.1:{upstream}"),
        ("frontend:3000", f"127.0.0.1:{frontend}"),
        ("staging-gateway:8080", f"127.0.0.1:{upstream}"),
    ):
        assert config.count(old) == 1, old
        config = config.replace(old, new)
    config += f'\nhttp://127.0.0.1:{upstream} {{\n  respond "upstream:{{method}}:{{uri}}" 200\n}}\n'
    config += f'\nhttp://127.0.0.1:{frontend} {{\n  respond "frontend:{{method}}:{{uri}}" 200\n}}\n'
    config_path = work / "Caddyfile"
    config_path.write_text(config)
    args = ("--config", str(config_path), "--adapter", "caddyfile")
    env = {**os.environ, "CHECKOUT_EDGE_BLOCK": "false", "XDG_DATA_HOME": str(work), "XDG_CONFIG_HOME": str(work)}
    run(str(binary), "validate", *args, env=env)
    with (
        log.open("w") as output,
        subprocess.Popen([binary, "run", *args], env=env, stdout=output, stderr=output) as server,  # noqa: S603
    ):
        try:
            for _ in range(25):
                try:
                    if probe(edge, "GET", "/api/v1/billing/access")[0] == 200:
                        break
                except OSError:
                    time.sleep(0.2)
            else:
                raise RuntimeError(log.read_text())

            for blocked in (False, True, False):
                value = str(blocked).lower()
                run(str(binary), "reload", *args, env={**env, "CHECKOUT_EDGE_BLOCK": value})
                for base in CHECKOUT_PATHS:
                    for path in (base, base + "/", base + "?probe=s17"):
                        code, content_type, body = probe(edge, "POST", path)
                        if blocked:
                            assert code == 503, (path, code, body)
                            assert content_type == "application/json", content_type
                            assert json.loads(body) == DENIED, body
                        else:
                            assert (code, body) == (200, f"upstream:POST:{path}"), (path, code, body)
                for method, path in (
                    ("POST", "/api/v1/payments/webhooks/yookassa"),
                    ("GET", "/api/v1/payments"),
                    ("GET", "/api/v1/billing/access"),
                    ("POST", "/api/v1/subscriptions/fixture/cancel"),
                ):
                    code, _, body = probe(edge, method, path)
                    assert (code, body) == (200, f"upstream:{method}:{path}"), (method, path, code, body)
                code, _, body = probe(edge, "GET", "/billing")
                assert (code, body) == (200, "frontend:GET:/billing"), (code, body)
                print(f"CHECKOUT_EDGE_BLOCK={value}: both checkout routes and all five pass-through controls verified")
        finally:
            server.terminate()
            server.wait(timeout=5)


def main() -> None:
    with tempfile.TemporaryDirectory(prefix="checkout-edge-") as temp:
        work = Path(temp)
        binary = work / "caddy"
        # Copy the production image's binary, with no pulls and no containers started.
        container = run("docker", "create", "--pull", "never", "--network", "none", "caddy:2-alpine").strip()
        try:
            run("docker", "cp", f"{container}:/usr/bin/caddy", str(binary))
        finally:
            run("docker", "rm", container)
        print(run(str(binary), "version").strip())
        exercise(work, binary, work / "caddy.log")


if __name__ == "__main__":
    main()
