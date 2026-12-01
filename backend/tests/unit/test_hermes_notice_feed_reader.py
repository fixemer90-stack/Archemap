"""Process-level contract for the restricted server command."""

import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

COMMAND = [sys.executable, "-I", "-m", "app.modules.analytics.hermes_notice_feed_reader"]
ACTIVE = "2026-06-01T07:00:00Z"
REQUEST = b'{"active_since":"2026-06-01T07:00:00Z","limit":50,"cursor":null}'
BACKEND = Path(__file__).resolve().parents[2]


def run_reader(
    raw: bytes, *, enabled: bool = True, args: tuple[str, ...] = (), original_command: str = ""
) -> subprocess.CompletedProcess[bytes]:
    env = {
        "PATH": os.defpath,
        "APP_DEBUG": "invalid-application-config",
        "DATABASE_URL": "invalid-application-dsn",
        "SSH_ORIGINAL_COMMAND": original_command,
    }
    if enabled:
        env.update(
            BUSINESS_HERMES_NOTICE_FEED_ENABLED="true",
            BUSINESS_HERMES_NOTICE_FEED_ACTIVE_SINCE=ACTIVE,
            BUSINESS_HERMES_NOTICE_FEED_DB_SOCKET="/invalid-reader-socket",
            BUSINESS_HERMES_NOTICE_FEED_DB_NAME="reader_test",
        )
    return subprocess.run(  # noqa: S603 - fixed Python module and test-only arguments
        [*COMMAND, *args], cwd=BACKEND, env=env, input=raw, capture_output=True, timeout=6, check=False
    )


def test_default_off_does_not_require_any_db_or_app_configuration() -> None:
    reply = run_reader(REQUEST, enabled=False)
    assert (reply.returncode, reply.stderr) == (0, b"")
    assert json.loads(reply.stdout) == {"status": "disabled", "notices": [], "next_cursor": None}


@pytest.mark.parametrize(
    "raw",
    [
        b"",
        b"\xff",
        b"[]",
        REQUEST + b"{}",
        REQUEST.replace(b'"limit":50', b'"limit":50,"limit":50'),
        REQUEST.replace(b'"limit":50', b'"limit":50.0'),
        REQUEST.replace(b'"limit":50', b'"limit":"50"'),
        REQUEST.replace(b'"limit":50', b'"limit":true'),
        REQUEST.replace(b'"limit":50', b'"limit":51'),
        REQUEST.replace(b'"limit":50', b'"limit":NaN'),
        REQUEST.replace(b'"limit":50', b'"limit":50,"now":"private-marker"'),
        REQUEST.replace(b'"limit":50', b'"limit":50,"database_url":"private-marker"'),
        REQUEST.replace(b',"cursor":null', b""),
        REQUEST.replace(b'"cursor":null', b'"cursor":{"through":0}'),
        REQUEST.replace(b'"cursor":null', b'"cursor":{"private-marker":true,"private-marker":false}'),
        REQUEST.replace(b"07:00:00Z", b"07:00:00"),
        REQUEST.replace(b"07:00:00Z", b"07:00:01Z"),
        REQUEST + (b" " * 512),
    ],
)
def test_invalid_request_fails_silently(raw: bytes) -> None:
    reply = run_reader(raw)
    assert (reply.returncode, reply.stdout, reply.stderr) == (2, b"", b"")


def test_disabled_still_requires_strict_request() -> None:
    reply = run_reader(REQUEST + b"{}", enabled=False)
    assert (reply.returncode, reply.stdout, reply.stderr) == (2, b"", b"")


def test_missing_db_is_silent() -> None:
    reply = run_reader(REQUEST)
    assert (reply.returncode, reply.stdout, reply.stderr) == (2, b"", b"")


def test_arguments_are_never_a_command_surface() -> None:
    reply = run_reader(REQUEST, enabled=False, args=("private-marker",))
    assert (reply.returncode, reply.stdout, reply.stderr) == (2, b"", b"")


def test_ssh_requested_command_is_rejected() -> None:
    reply = run_reader(REQUEST, enabled=False, original_command="private-marker")
    assert (reply.returncode, reply.stdout, reply.stderr) == (2, b"", b"")


def test_open_stdin_cannot_hold_reader_forever() -> None:
    with subprocess.Popen(  # noqa: S603 - fixed isolated Python module
        COMMAND,
        cwd=BACKEND,
        env={"PATH": os.defpath},
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
    ) as process:
        assert process.stdin is not None and process.stdout is not None and process.stderr is not None
        try:
            process.stdin.write(REQUEST)
            process.stdin.flush()
            assert process.wait(timeout=4.8) == 2
            assert (process.stdout.read(), process.stderr.read()) == (b"", b"")
        finally:
            if process.poll() is None:
                process.kill()
