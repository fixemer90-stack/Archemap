"""Hermes-host E23 sender: one plain-text HTTPS POST, no Hermes CLI retries.

Use a trusted no-argument sender wrapper to run, from the pinned backend root,
`/absolute/python -m scripts.hermes_notice_telegram_sender /absolute/private/route.json`.
The operator must pin the existing Hermes bot token and approved numeric home
chat and topic using a runtime-user-owned 0600 JSON file inside a private
runtime-user-owned directory on the Hermes host:
`{"bot_token": "...", "chat_id": -1001234567890, "thread_id": null}`.
Null sends without a topic parameter. Never put the credential on the app host,
in the wrapper, or on argv. Recheck the pin after any Hermes route/token change.
The receiver supplies the total wall-clock deadline and the durable no-replay fence.
"""

import json
import os
import re
import ssl
import stat
import sys
from contextlib import closing
from http.client import HTTPSConnection
from pathlib import Path
from typing import BinaryIO, TextIO

from scripts.hermes_notice_receiver import TEMPLATES, UnavailableError, _fields, _json

_ALLOWED_BYTES = frozenset(text.encode("ascii") for text in TEMPLATES.values())
_MAX_TEXT_BYTES = max(map(len, _ALLOWED_BYTES))
_MAX_CONFIG_BYTES = 1024
_MAX_RESPONSE_BYTES = 16 * 1024
_SOCKET_TIMEOUT = 2.0
_BOT_TOKEN = re.compile(r"[1-9][0-9]{0,19}:[A-Za-z0-9_-]{20,128}")


def _config(path: Path) -> tuple[str, int, int | None]:
    if not path.is_absolute():
        raise UnavailableError
    parent_fd = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        parent = os.fstat(parent_fd)
        if parent.st_uid != os.geteuid() or parent.st_mode & 0o077:
            raise UnavailableError
        fd = os.open(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent_fd)
    finally:
        os.close(parent_fd)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or stat.S_IMODE(info.st_mode) != 0o600 or info.st_uid != os.geteuid():
            raise UnavailableError
        payload = _json(stream.read(_MAX_CONFIG_BYTES + 1), _MAX_CONFIG_BYTES)
        fields = _fields(payload, "bot_token", "chat_id", "thread_id")
    token, chat, thread = fields["bot_token"], fields["chat_id"], fields["thread_id"]
    if not isinstance(token, str) or not _BOT_TOKEN.fullmatch(token):
        raise UnavailableError
    # Telegram chat IDs may be signed and have at most 52 significant bits.
    if type(chat) is not int or not 0 < abs(chat) < 2**52:
        raise UnavailableError
    # General forum topic (1) has no explicit sendMessage thread parameter.
    if thread is not None and (type(thread) is not int or not 1 < thread < 2**31):
        raise UnavailableError
    return token, chat, thread


def _matches_receipt(raw: bytes, chat: int, thread: int | None, text: str) -> bool:
    payload = _fields(_json(raw, _MAX_RESPONSE_BYTES), "ok", "result")
    result = payload["result"]
    if payload["ok"] is not True or not isinstance(result, dict):
        return False
    message_id, actual_chat = result.get("message_id"), result.get("chat")
    if (
        type(message_id) is not int
        or message_id <= 0
        or not isinstance(actual_chat, dict)
        or type(actual_chat.get("id")) is not int
        or actual_chat["id"] != chat
        or result.get("text") != text
        or "direct_messages_topic" in result
        or "business_connection_id" in result
    ):
        return False
    if thread is None:
        return "message_thread_id" not in result and "is_topic_message" not in result
    actual_thread = result.get("message_thread_id")
    return type(actual_thread) is int and actual_thread == thread and result.get("is_topic_message") is True


def _send_once(token: str, chat: int, thread: int | None, text: str) -> bool:
    body: dict[str, str | int] = {"chat_id": chat, "text": text}
    if thread is not None:
        body["message_thread_id"] = thread
    # HTTPSConnection does not follow redirects, use env proxies, or retry a POST.
    # Construct the TLS context explicitly so SSLKEYLOGFILE is never honored.
    tls = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    tls.load_default_certs()
    with closing(HTTPSConnection("api.telegram.org", timeout=_SOCKET_TIMEOUT, context=tls)) as conn:
        conn.request(
            "POST",
            f"/bot{token}/sendMessage",
            body=json.dumps(body).encode("ascii"),
            headers={"Content-Type": "application/json", "Connection": "close"},
        )
        with conn.getresponse() as response:
            if response.status != 200:
                return False
            raw = response.read(_MAX_RESPONSE_BYTES + 1)
            # A bounded read can return an apparently valid JSON prefix on premature EOF.
            return response.length in (None, 0) and _matches_receipt(raw, chat, thread, text)


def main(args: list[str], stdin: BinaryIO, stdout: TextIO) -> int:
    acknowledged = False
    try:
        if len(args) == 1:
            raw = stdin.read(_MAX_TEXT_BYTES + 1)
            if raw in _ALLOWED_BYTES:
                token, chat, thread = _config(Path(args[0]))
                acknowledged = _send_once(token, chat, thread, raw.decode("ascii"))
    except Exception:
        # Do not print or log exceptions: they can include the secret URL or raw response.
        acknowledged = False
    stdout.write('{"status":"acknowledged"}\n' if acknowledged else '{"status":"indeterminate"}\n')
    return 0 if acknowledged else 1


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:], sys.stdin.buffer, sys.stdout))
