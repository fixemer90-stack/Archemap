"""Offline process/SQLite proof for the separately invoked E23 receiver."""

import json
import os
import sqlite3
import subprocess
import sys
import time
from datetime import UTC, datetime, timedelta
from hashlib import sha256
from pathlib import Path

import pytest

from app.modules.analytics.operator_notice_feed import OperatorNoticePage

SCRIPT = Path(__file__).resolve().parents[2] / "scripts/hermes_notice_receiver.py"
POISON = "synthetic-private-marker"
MESSAGE = "Astrotype monitoring: projection backlog opened."


class Harness:
    def __init__(self, path: Path) -> None:
        self.path = path
        path.chmod(0o700)
        self.db = path / "delivery.sqlite3"
        self.active = datetime.now(UTC) - timedelta(days=2)
        self.created = datetime.now(UTC) - timedelta(minutes=1)
        self.reader = self.helper(
            "reader",
            """request = json.load(sys.stdin)
with (root / 'requests').open('a') as stream:
    stream.write(json.dumps(request) + '\\n')
page = root / ('continuation' if request['cursor'] else 'page')
sys.stdout.buffer.write(page.read_bytes())
""",
        )
        self.sender = self.helper(
            "sender",
            """message = sys.stdin.read()
(root / 'attempts').open('a').write(message + '\\n')
mode = (root / 'mode').read_text()
if mode == 'block':
    (root / 'entered').touch()
    while not (root / 'release').exists():
        time.sleep(0.01)
if mode == 'timeout':
    time.sleep(30)
if mode == 'extra':
    print(json.dumps({'status': 'acknowledged', 'receipt': 'synthetic-private-marker'}))
elif mode == 'oversize':
    print('synthetic-private-marker' * 4096)
elif mode == 'bad_json':
    print('synthetic-private-marker')
elif mode == 'duplicate':
    print('{"status":"indeterminate","status":"acknowledged"}')
else:
    print(json.dumps({'status': 'indeterminate' if mode == 'unknown' else 'acknowledged'}))
print('synthetic-private-marker', file=sys.stderr)
if mode == 'nonzero':
    sys.exit(9)
""",
        )
        (path / "mode").write_text("ack")
        self.notice = self.make_notice(self.created)
        self.page([self.notice])

    def helper(self, name: str, code: str) -> Path:
        file = self.path / name
        file.write_text(
            f"#!{sys.executable}\nimport sys, json, time\nfrom pathlib import Path\n"
            f"root = Path(__file__).parent\n{code}"
        )
        file.chmod(0o700)
        return file

    @staticmethod
    def make_notice(created: datetime, code: str = "projection_backlog", kind: str = "opened") -> dict[str, str]:
        identity = f"astrotype/operator-notice/v1:{code}:{kind}:{created.isoformat()}"
        return {
            "notice_id": sha256(identity.encode("ascii")).hexdigest(),
            "code": code,
            "kind": kind,
            "created_at": created.isoformat(),
            "expires_at": (created + timedelta(days=1)).isoformat(),
        }

    def page(
        self,
        notices: list[dict[str, str]],
        cursor: dict[str, str] | None = None,
        *,
        name: str = "page",
        status: str = "ok",
    ) -> None:
        (self.path / name).write_text(json.dumps({"status": status, "notices": notices, "next_cursor": cursor}))

    def cursor(self, notice: dict[str, str], through: datetime | None = None) -> dict[str, str]:
        through = through or datetime.now(UTC)
        return {
            "active_since": self.active.isoformat(),
            "through": through.isoformat(),
            "expires_at": (through + timedelta(minutes=5)).isoformat(),
            **{f"after_{key}": notice[key] for key in ("created_at", "code", "kind")},
        }

    def command(self) -> list[str]:
        return [
            sys.executable,
            str(SCRIPT),
            "poll",
            "--state",
            str(self.db),
            "--reader",
            str(self.reader),
            "--sender",
            str(self.sender),
            "--active-since",
            self.active.isoformat(),
        ]

    def init(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - fixed test interpreter and local receiver
            [sys.executable, str(SCRIPT), "init-state", "--state", str(self.db)],
            capture_output=True,
            text=True,
            timeout=10,
            check=False,
        )

    def run(self) -> subprocess.CompletedProcess[str]:
        return subprocess.run(  # noqa: S603 - fixed test interpreter and local receiver
            self.command(), capture_output=True, text=True, timeout=10, check=False
        )

    def rows(self) -> list[tuple[str, str]]:
        with sqlite3.connect(f"{self.db.as_uri()}?mode=ro", uri=True) as conn:
            return list(conn.execute("SELECT notice_id, status FROM delivery ORDER BY notice_id"))

    def attempts(self) -> list[str]:
        file = self.path / "attempts"
        return file.read_text().splitlines() if file.exists() else []


def assert_safe(result: subprocess.CompletedProcess[str], status: str, code: int) -> None:
    assert result.returncode == code, (result.stdout, result.stderr)
    assert result.stdout == f"hermes_notice_receiver={status}\n"
    assert result.stderr == ""


@pytest.fixture
def harness(tmp_path: Path) -> Harness:
    fixture = Harness(tmp_path)
    assert_safe(fixture.init(), "initialized", 0)
    return fixture


def test_acknowledged_delivery_uses_only_local_template_and_survives_restart(harness: Harness) -> None:
    page = OperatorNoticePage.model_validate({"status": "ok", "notices": [harness.notice]})
    (harness.path / "page").write_text(page.model_dump_json())
    assert_safe(harness.run(), "acknowledged", 0)
    assert harness.rows() == [(harness.notice["notice_id"], "acknowledged")]
    assert_safe(harness.run(), "idle", 0)
    assert harness.attempts() == [MESSAGE]
    requests = [json.loads(row) for row in (harness.path / "requests").read_text().splitlines()]
    assert requests == [{"active_since": harness.active.isoformat(), "limit": 50, "cursor": None}] * 2
    assert POISON.encode() not in harness.db.read_bytes()


@pytest.mark.parametrize("mode", ["unknown", "bad_json", "extra", "oversize", "nonzero", "duplicate", "timeout"])
def test_non_ack_is_indeterminate_and_never_replayed(harness: Harness, mode: str) -> None:
    (harness.path / "mode").write_text(mode)
    assert_safe(harness.run(), "indeterminate", 1)
    assert harness.rows() == [(harness.notice["notice_id"], "indeterminate")]
    (harness.path / "mode").write_text("ack")
    assert_safe(harness.run(), "idle", 0)
    assert harness.attempts() == [MESSAGE]
    assert POISON.encode() not in harness.db.read_bytes()


def test_failed_ack_write_keeps_claim_and_does_not_block_new_notices(harness: Harness) -> None:
    with sqlite3.connect(harness.db) as conn:
        conn.execute(f"""
            CREATE TRIGGER refuse_ack BEFORE UPDATE ON delivery
            BEGIN SELECT RAISE(ABORT, '{POISON}'); END
        """)
    assert_safe(harness.run(), "indeterminate", 1)
    assert harness.rows() == [(harness.notice["notice_id"], "indeterminate")]
    with sqlite3.connect(harness.db) as conn:
        conn.execute("DROP TRIGGER refuse_ack")
    later = harness.make_notice(harness.created + timedelta(seconds=1), kind="resolved")
    harness.page([harness.notice, later])
    assert_safe(harness.run(), "acknowledged", 0)
    assert dict(harness.rows()) == {
        harness.notice["notice_id"]: "indeterminate",
        later["notice_id"]: "acknowledged",
    }
    assert harness.attempts() == [MESSAGE, "Astrotype monitoring: projection backlog resolved."]


def test_live_competitor_and_killed_receiver_cannot_replay_committed_claim(harness: Harness) -> None:
    (harness.path / "mode").write_text("block")
    with subprocess.Popen(  # noqa: S603 - fixed test interpreter and local receiver
        harness.command(), stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
    ) as first:
        try:
            deadline = time.monotonic() + 5
            while not (harness.path / "entered").exists() and first.poll() is None and time.monotonic() < deadline:
                time.sleep(0.01)
            assert (harness.path / "entered").exists()
            assert harness.rows() == [(harness.notice["notice_id"], "indeterminate")]
            assert_safe(harness.run(), "busy", 3)
            first.kill()
            assert first.wait(timeout=5) == -9
            (harness.path / "mode").write_text("ack")
            assert_safe(harness.run(), "idle", 0)
            assert harness.rows() == [(harness.notice["notice_id"], "indeterminate")]
            assert harness.attempts() == [MESSAGE]
        finally:
            (harness.path / "release").touch()
            if first.poll() is None:
                first.kill()


def test_missing_state_is_not_recreated_by_poll(tmp_path: Path) -> None:
    harness = Harness(tmp_path)
    assert_safe(harness.run(), "unavailable", 2)
    assert not harness.db.exists()
    assert not (harness.path / "requests").exists()
    assert harness.attempts() == []


def test_invalid_activation_offset_fails_before_reader(harness: Harness) -> None:
    command = harness.command()
    command[-1] = "2026-01-01T00:00:00+00:99"
    result = subprocess.run(  # noqa: S603 - fixed test interpreter and local receiver
        command, capture_output=True, text=True, timeout=10, check=False
    )
    assert_safe(result, "unavailable", 2)
    assert not (harness.path / "requests").exists()
    assert harness.rows() == []


def test_explicit_initialization_cannot_replace_existing_fences(harness: Harness) -> None:
    assert_safe(harness.run(), "acknowledged", 0)
    assert_safe(harness.init(), "unavailable", 2)
    assert harness.rows() == [(harness.notice["notice_id"], "acknowledged")]
    assert harness.db.stat().st_mode & 0o777 == 0o600


def test_executable_path_is_not_shell_input(harness: Harness) -> None:
    harness.sender = harness.sender.rename(harness.path / "sender ; discarded")
    assert_safe(harness.run(), "acknowledged", 0)
    assert harness.attempts() == [MESSAGE]


def test_expired_notice_is_not_claimed_or_sent(harness: Harness) -> None:
    harness.page([harness.make_notice(datetime.now(UTC) - timedelta(days=1, seconds=1))])
    assert_safe(harness.run(), "idle", 0)
    assert harness.rows() == []
    assert harness.attempts() == []


def test_expiry_is_checked_after_reader_execution(harness: Harness) -> None:
    harness.page([harness.make_notice(datetime.now(UTC) - timedelta(days=1) + timedelta(seconds=1))])
    harness.reader = harness.helper(
        "slow-reader", "time.sleep(1.05)\nsys.stdout.buffer.write((root / 'page').read_bytes())\n"
    )
    assert_safe(harness.run(), "idle", 0)
    assert harness.rows() == []
    assert harness.attempts() == []


def test_disabled_page_has_no_delivery_writes(harness: Harness) -> None:
    harness.page([], status="disabled")
    assert_safe(harness.run(), "disabled", 4)
    assert harness.rows() == []
    assert harness.attempts() == []


@pytest.mark.parametrize(
    "invalid", ["code", "kind", "identity", "extra", "expiry", "naive", "future", "before_activation"]
)
def test_bad_notice_rejects_whole_page_without_leaks(harness: Harness, invalid: str) -> None:
    later = harness.created + timedelta(seconds=1)
    notice = harness.make_notice(later)
    if invalid == "code":
        notice = harness.make_notice(later, code=POISON)
    elif invalid == "kind":
        notice = harness.make_notice(later, kind="reminder")
    elif invalid == "identity":
        notice["notice_id"] = "0" * 64
    elif invalid == "extra":
        notice["payload"] = POISON
    elif invalid == "expiry":
        notice["expires_at"] = later.isoformat()
    elif invalid == "naive":
        notice["created_at"] = later.replace(tzinfo=None).isoformat()
    elif invalid == "future":
        notice = harness.make_notice(datetime.now(UTC) + timedelta(minutes=1))
    else:
        notice = harness.make_notice(harness.active)
    harness.page([harness.notice, notice])
    assert_safe(harness.run(), "unavailable", 2)
    assert harness.rows() == []
    assert harness.attempts() == []
    assert POISON.encode() not in harness.db.read_bytes()


def first_page(harness: Harness) -> list[dict[str, str]]:
    return [harness.make_notice(harness.created + timedelta(microseconds=i)) for i in range(50)]


def test_cursor_keeps_window_pinned_and_late_row_is_found_on_next_poll(harness: Harness) -> None:
    notices = first_page(harness)
    cursor = harness.cursor(notices[-1])
    later = harness.make_notice(harness.created + timedelta(seconds=1), kind="resolved")
    harness.page(notices, cursor)
    harness.page([later], name="continuation")
    # Simulate a backlog of already delivered notices without 49 extra process launches.
    with sqlite3.connect(harness.db) as conn:
        conn.executemany(
            "INSERT INTO delivery VALUES (?, 'acknowledged')", [(row["notice_id"],) for row in notices[:-1]]
        )
    assert_safe(harness.run(), "acknowledged", 0)
    assert_safe(harness.run(), "acknowledged", 0)
    assert harness.attempts() == [MESSAGE, "Astrotype monitoring: projection backlog resolved."]
    requests = [json.loads(row) for row in (harness.path / "requests").read_text().splitlines()]
    assert requests[0]["cursor"] is None
    assert requests[1]["cursor"] == cursor
    late = harness.make_notice(harness.created - timedelta(seconds=1), code="projector_stale")
    harness.page([late])
    assert_safe(harness.run(), "acknowledged", 0)
    assert harness.attempts()[-1] == "Astrotype monitoring: projector stale opened."


@pytest.mark.parametrize("invalid", ["scope", "boundary", "stale", "shifted", "overlap", "short", "beyond_through"])
def test_cursor_validation_prevents_dispatch_from_invalid_snapshot(harness: Harness, invalid: str) -> None:
    notices = first_page(harness)
    through = datetime.now(UTC) - timedelta(seconds=5)
    cursor = harness.cursor(notices[-1], through)
    second = [harness.make_notice(harness.created + timedelta(seconds=1, microseconds=i)) for i in range(50)]
    next_cursor = harness.cursor(second[-1], through)
    if invalid == "scope":
        cursor["active_since"] = (harness.active + timedelta(seconds=1)).isoformat()
    elif invalid == "boundary":
        cursor["after_created_at"] = harness.created.isoformat()
    elif invalid == "stale":
        created = datetime.now(UTC) - timedelta(minutes=10)
        notices = [harness.make_notice(created + timedelta(microseconds=i)) for i in range(50)]
        cursor = harness.cursor(notices[-1], created + timedelta(seconds=1))
    elif invalid == "shifted":
        next_cursor = harness.cursor(second[-1], through + timedelta(seconds=1))
    elif invalid == "overlap":
        second[0] = notices[-1]
    elif invalid == "short":
        notices = notices[-1:]
    else:
        second[-1] = harness.make_notice(through + timedelta(seconds=1))
        next_cursor = harness.cursor(second[-1], through)
    harness.page(notices, cursor)
    harness.page(second, next_cursor, name="continuation")
    assert_safe(harness.run(), "unavailable", 2)
    assert harness.rows() == []
    assert harness.attempts() == []


@pytest.mark.parametrize(
    "raw",
    [b"x" * 32769, b'{"status":"disabled","status":"ok","notices":[],"next_cursor":null}', b"\xff"],
)
def test_malformed_or_oversized_reader_output_is_rejected(harness: Harness, raw: bytes) -> None:
    (harness.path / "page").write_bytes(raw)
    assert_safe(harness.run(), "unavailable", 2)
    assert harness.attempts() == []
    assert harness.rows() == []


def test_reader_and_sender_do_not_receive_ambient_environment(
    harness: Harness, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("SYNTHETIC_SECRET", POISON)
    guard = "import os\nassert 'SYNTHETIC_SECRET' not in os.environ\n"
    for helper in (harness.reader, harness.sender):
        header, body = helper.read_text().split("\n", 1)
        helper.write_text(header + "\n" + guard + body)
    assert_safe(harness.run(), "acknowledged", 0)
    assert harness.attempts() == [MESSAGE]
    assert os.environ["SYNTHETIC_SECRET"] == POISON
