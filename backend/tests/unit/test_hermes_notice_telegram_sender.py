"""Offline contracts for the E23 one-request Telegram adapter."""

import io
import json
import socket
import sys
from http.client import HTTPResponse
from pathlib import Path
from unittest.mock import patch

import pytest
from scripts import hermes_notice_receiver as receiver
from scripts import hermes_notice_telegram_sender as adapter

MESSAGE = b"Astrotype monitoring: projection backlog opened."
CHAT = -1001234567890
THREAD = 42
TOKEN = "123456:synthetic-not-a-real-telegram-token"
ACK = '{"status":"acknowledged"}\n'
UNKNOWN = '{"status":"indeterminate"}\n'


def write_config(tmp_path: Path, thread: int | None = THREAD) -> Path:
    tmp_path.chmod(0o700)
    config = tmp_path / "telegram.json"
    config.write_text(json.dumps({"bot_token": TOKEN, "chat_id": CHAT, "thread_id": thread}))
    config.chmod(0o600)
    return config


def receipt(thread: int | None = THREAD) -> dict[str, object]:
    result: dict[str, object] = {"message_id": 123, "chat": {"id": CHAT}, "text": MESSAGE.decode("ascii")}
    if thread is not None:
        result.update(message_thread_id=thread, is_topic_message=True)
    return {"ok": True, "result": result}


@pytest.fixture(autouse=True)
def no_network(monkeypatch: pytest.MonkeyPatch) -> None:
    def forbidden(*args: object, **kwargs: object) -> None:
        pytest.fail("unexpected network access")

    monkeypatch.setattr(socket, "create_connection", forbidden)


def test_one_direct_post_acknowledges_only_matching_receipt(tmp_path: Path) -> None:
    config = write_config(tmp_path)
    out = io.StringIO()
    with patch.object(adapter, "HTTPSConnection") as factory:
        conn = factory.return_value
        response = conn.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.length = 0
        response.read.return_value = json.dumps(receipt()).encode()
        assert adapter.main([str(config)], io.BytesIO(MESSAGE), out) == 0
    assert out.getvalue() == ACK
    assert factory.call_args.args == ("api.telegram.org",)
    conn.request.assert_called_once()
    method, route = conn.request.call_args.args[:2]
    assert (method, route) == ("POST", f"/bot{TOKEN}/sendMessage")
    assert json.loads(conn.request.call_args.kwargs["body"]) == {
        "chat_id": CHAT,
        "message_thread_id": THREAD,
        "text": MESSAGE.decode("ascii"),
    }
    conn.getresponse.assert_called_once_with()
    assert receiver._json(out.getvalue().encode(), receiver.RECEIPT_BYTES) == {"status": "acknowledged"}


@pytest.mark.parametrize("message", [text.encode("ascii") for text in receiver.TEMPLATES.values()])
def test_all_exact_templates_are_accepted_without_adding_a_thread(tmp_path: Path, message: bytes) -> None:
    config = write_config(tmp_path, None)
    with patch.object(adapter, "HTTPSConnection") as factory:
        conn = factory.return_value
        response = conn.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.length = 0
        parsed = {"ok": True, "result": {"chat": {"id": CHAT}, "text": message.decode(), "message_id": 123}}
        response.read.return_value = json.dumps(parsed).encode()
        out = io.StringIO()
        assert adapter.main([str(config)], io.BytesIO(message), out) == 0
    assert out.getvalue() == ACK
    conn.request.assert_called_once()
    assert json.loads(conn.request.call_args.kwargs["body"]) == {"chat_id": CHAT, "text": message.decode()}


@pytest.mark.parametrize("message", [b"", MESSAGE + b"\n", b" " + MESSAGE, b"\xff", b"MEDIA:/secret", b"A" * 4096])
def test_non_allowlisted_input_does_not_even_load_credentials(message: bytes) -> None:
    out = io.StringIO()
    with patch.object(adapter, "_config") as config, patch.object(adapter, "HTTPSConnection") as factory:
        assert adapter.main(["/not-read"], io.BytesIO(message), out) == 1
    assert out.getvalue() == UNKNOWN
    config.assert_not_called()
    factory.assert_not_called()


@pytest.mark.parametrize(
    "variant",
    ["mode", "parent_mode", "symlink", "relative", "invalid", "topic_1", "username", "duplicate"],
)
def test_untrusted_route_never_dispatches(tmp_path: Path, variant: str) -> None:
    config = write_config(tmp_path)
    if variant == "mode":
        config.chmod(0o640)
    elif variant == "parent_mode":
        tmp_path.chmod(0o750)
    elif variant == "symlink":
        link = tmp_path / "link"
        link.symlink_to(config)
        config = link
    elif variant == "relative":
        config = Path(config.name)
    elif variant == "invalid":
        config.write_text(json.dumps({"bot_token": TOKEN + "/getMe", "chat_id": CHAT, "thread_id": THREAD}))
    elif variant == "topic_1":
        write_config(tmp_path, 1)
    elif variant == "username":
        config.write_text(json.dumps({"bot_token": TOKEN, "chat_id": "@home", "thread_id": THREAD}))
    else:
        config.write_text(f'{{"bot_token":"{TOKEN}","chat_id":1,"chat_id":{CHAT},"thread_id":42}}')
    out = io.StringIO()
    with patch.object(adapter, "HTTPSConnection") as factory:
        assert adapter.main([str(config)], io.BytesIO(MESSAGE), out) == 1
    assert out.getvalue() == UNKNOWN
    factory.assert_not_called()


@pytest.mark.parametrize("status", [302, 400, 429, 500, 504])
def test_http_error_does_not_follow_redirect_or_retry(tmp_path: Path, status: int) -> None:
    config = write_config(tmp_path)
    out = io.StringIO()
    with patch.object(adapter, "HTTPSConnection") as factory:
        conn = factory.return_value
        response = conn.getresponse.return_value.__enter__.return_value
        response.status = status
        response.read.return_value = json.dumps(receipt()).encode()
        assert adapter.main([str(config)], io.BytesIO(MESSAGE), out) == 1
    assert out.getvalue() == UNKNOWN
    conn.request.assert_called_once()
    conn.getresponse.assert_called_once_with()
    response.read.assert_not_called()


@pytest.mark.parametrize(
    "changes",
    [
        {"message_id": 0},
        {"message_id": -1},
        {"message_id": "123"},
        {"message_id": True},
        {"message_id": None},
        {"chat": {"id": 333}},
        {"chat": {"id": str(CHAT)}},
        {"message_thread_id": None},
        {"message_thread_id": THREAD + 1},
        {"is_topic_message": 1},
        {"text": TOKEN},
        {"direct_messages_topic": {"topic_id": 42}},
        {"business_connection_id": "other"},
    ],
)
def test_ack_requires_destination_topic_text_and_positive_integer_id(
    tmp_path: Path,
    changes: dict[str, object],
) -> None:
    config = write_config(tmp_path)
    raw = receipt()
    result = raw["result"]
    assert isinstance(result, dict)
    result.update(changes)
    out = io.StringIO()
    with patch.object(adapter, "HTTPSConnection") as factory:
        conn = factory.return_value
        response = conn.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.length = 0
        response.read.return_value = json.dumps(raw).encode()
        assert adapter.main([str(config)], io.BytesIO(MESSAGE), out) == 1
    assert out.getvalue() == UNKNOWN
    conn.request.assert_called_once()


@pytest.mark.parametrize(
    "response_bytes",
    [b"not JSON", b"{" + b" " * 20000, b'{"ok":false,"ok":true,"result":{}}', b'{"ok":true}', b'{"ok":1}'],
)
def test_unrecognized_response_is_indeterminate(tmp_path: Path, response_bytes: bytes) -> None:
    config = write_config(tmp_path)
    out = io.StringIO()
    with patch.object(adapter, "HTTPSConnection") as factory:
        conn = factory.return_value
        response = conn.getresponse.return_value.__enter__.return_value
        response.status = 200
        response.length = 0
        response.read.return_value = response_bytes
        assert adapter.main([str(config)], io.BytesIO(MESSAGE), out) == 1
    assert out.getvalue() == UNKNOWN
    conn.request.assert_called_once()
    response.read.assert_called_once_with(16 * 1024 + 1)


def test_timeout_detail_is_not_printed_or_retried(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    config = write_config(tmp_path)
    with patch.object(adapter, "HTTPSConnection") as factory:
        conn = factory.return_value
        conn.getresponse.side_effect = TimeoutError(f"/bot{TOKEN}/sendMessage")
        assert adapter.main([str(config)], io.BytesIO(MESSAGE), sys.stdout) == 1
    assert capsys.readouterr() == (UNKNOWN, "")
    conn.request.assert_called_once()
    conn.getresponse.assert_called_once()


def test_truncated_http_body_cannot_acknowledge_a_valid_json_prefix(tmp_path: Path) -> None:
    body = json.dumps(receipt()).encode()
    wire = f"HTTP/1.1 200 OK\r\nContent-Length: {len(body) + 1}\r\n\r\n".encode() + body
    config = write_config(tmp_path)
    out = io.StringIO()
    with patch.object(adapter, "HTTPSConnection") as factory:
        conn = factory.return_value
        conn.sock.makefile.return_value = io.BytesIO(wire)
        response = HTTPResponse(conn.sock)
        response.begin()
        conn.getresponse.return_value = response
        assert adapter.main([str(config)], io.BytesIO(MESSAGE), out) == 1
    assert out.getvalue() == UNKNOWN
    conn.request.assert_called_once()


@pytest.mark.parametrize("lose_response", [False, True])
def test_local_delivery_process_smoke_does_not_repeat_post(tmp_path: Path, lose_response: bool) -> None:
    config = write_config(tmp_path)
    sender = tmp_path / "sender"
    calls = tmp_path / "calls"
    sender.write_text(
        f"#!{sys.executable}\n"
        "import sys\n"
        "from pathlib import Path\n"
        "from unittest.mock import patch\n"
        f"sys.path.insert(0, {str(Path(adapter.__file__).resolve().parents[1])!r})\n"
        "from scripts import hermes_notice_telegram_sender as adapter\n"
        "with patch.object(adapter, 'HTTPSConnection') as factory:\n"
        "    connection = factory.return_value\n"
        "    def record(*args, **kwargs):\n"
        f"        with Path({str(calls)!r}).open('ab') as stream:\n"
        "            stream.write(b'post\\n')\n"
        "    connection.request.side_effect = record\n"
        f"    if {lose_response!r}:\n"
        f"        connection.getresponse.side_effect = TimeoutError({TOKEN!r})\n"
        "    response = connection.getresponse.return_value.__enter__.return_value\n"
        "    response.status = 200\n"
        "    response.length = 0\n"
        f"    response.read.return_value = {json.dumps(receipt()).encode()!r}\n"
        f"    raise SystemExit(adapter.main([{str(config)!r}], sys.stdin.buffer, sys.stdout))\n"
    )
    sender.chmod(0o700)
    outcome = receiver.LocalDeliveryTransport(sender).send(MESSAGE.decode())
    expected = receiver.DeliveryOutcome.INDETERMINATE if lose_response else receiver.DeliveryOutcome.ACKNOWLEDGED
    assert outcome is expected
    assert calls.read_bytes() == b"post\n"
