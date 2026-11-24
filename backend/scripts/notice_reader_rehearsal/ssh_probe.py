"""Runs from the relay container; never invokes a sender or creates journal state."""

import json
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

from scripts.hermes_notice_receiver import LocalFeedReader, _read_window

CONTROL = Path("/run/control")


def ssh(
    *args: str, key: str = "relay", pin: str = "known_hosts", tail: tuple[str, ...] = ()
) -> subprocess.CompletedProcess[bytes]:
    command = [
        "/usr/bin/ssh",
        "-F",
        "/dev/null",
        "-T",
        "-p",
        "2222",
        "-oBatchMode=yes",
        "-oIdentitiesOnly=yes",
        "-oIdentityAgent=none",
        "-oStrictHostKeyChecking=yes",
        "-oGlobalKnownHostsFile=/dev/null",
        f"-oUserKnownHostsFile={CONTROL / pin}",
        "-oUpdateHostKeys=no",
        "-oConnectTimeout=2",
        "-i",
        str(CONTROL / key),
        *args,
        "notice_reader@127.0.0.1",
        *tail,
    ]
    raw = json.dumps({"active_since": (CONTROL / "activation").read_text().strip(), "limit": 50, "cursor": None})
    # Fixed OpenSSH executable and synthetic scenario arguments, no shell.
    return subprocess.run(command, input=raw.encode(), capture_output=True, timeout=5, env={}, check=False)  # noqa: S603


def deny(result: subprocess.CompletedProcess[bytes], code: int, diagnostic: bytes = b"") -> None:
    assert result.returncode == code and not result.stdout and diagnostic in result.stderr, result


if __name__ == "__main__":
    assert not Path("/notice-socket").exists() and not Path("/var/run/docker.sock").exists()
    # The receiver's own adapter enforces five seconds per call and validates the whole two-page window.
    if sys.argv[1:] == ["outage"]:
        deny(ssh(), 2)
        print("PASS pinned SSH command silently failed closed; DB unavailable within 5s")
        raise SystemExit(0)
    start = time.monotonic()
    notices = _read_window(
        LocalFeedReader(Path("/rehearsal/ssh-adapter")),
        datetime.fromisoformat((CONTROL / "activation").read_text().strip()),
    )
    assert notices is not None and len(notices) == 52
    print(
        f"PASS pinned SSH actual receiver adapter validated two pages (52 notices in {time.monotonic() - start:.2f}s)"
    )
    deny(ssh(key="wrong"), 255, b"Permission denied (publickey)")
    deny(ssh(pin="wrong_hosts"), 255, b"Host key verification failed")
    deny(ssh(tail=("id",)), 2)
    deny(ssh(tail=("/bin/sh",)), 2)
    # A requested PTY fails independently of the session's exit code (OpenSSH versions differ).
    tty = ssh("-tt")
    assert not tty.stdout and b"PTY allocation request failed" in tty.stderr, tty
    deny(ssh("-s", tail=("sftp",)), 255, b"subsystem request failed")
    deny(ssh("-W", "127.0.0.1:2222"), 255, b"administratively prohibited")
    deny(
        ssh("-N", "-oExitOnForwardFailure=yes", "-R", "127.0.0.1:32222:127.0.0.1:2222"),
        255,
        b"remote port forwarding failed",
    )
    deny(
        ssh("-N", "-oExitOnForwardFailure=yes", "-R", "/run/control/forward.sock:127.0.0.1:2222"),
        255,
        b"remote port forwarding failed",
    )
    print("PASS wrong SSH key and pin; remote command, shell, SFTP, PTY, TCP and Unix-socket forwarding denied")
