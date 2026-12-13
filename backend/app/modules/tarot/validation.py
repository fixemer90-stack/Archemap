"""Technical validation, not editorial filtering, for Tarot completions."""

import json
import re

from app.modules.llm.exceptions import LLMInvalidResponseError
from app.modules.tarot.prompts import TarotMessages

_ROLE_MARKER = re.compile(r"<\|(?:im_start|im_end|start_header_id|end_header_id|eot_id|system|user|assistant)\|>")


def _invalid(message: str) -> LLMInvalidResponseError:
    return LLMInvalidResponseError(message, code="llm_invalid_response")


def _no_duplicate_keys(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise _invalid("Duplicate key in Tarot completion")
        result[key] = value
    return result


def decode_envelope(raw: bytes) -> object:
    try:
        return json.loads(raw, object_pairs_hook=_no_duplicate_keys)
    except (ValueError, RecursionError):
        raise _invalid("Invalid JSON in Tarot provider envelope") from None


def _contains_input(body: str, user: str) -> bool:
    if user in body:
        return True
    expected = json.loads(user)
    decoder = json.JSONDecoder(object_pairs_hook=_no_duplicate_keys)
    # Inspect only plausible top-level copies, not every brace in free prose.
    candidates = re.finditer(r'\{\s*"(?:spread|question|cards|natal)"\s*:', body)
    for match in candidates:
        try:
            candidate, _ = decoder.raw_decode(body, match.start())
        except (ValueError, RecursionError, LLMInvalidResponseError):
            continue
        if candidate == expected:
            return True
    return False


def validate_completion(envelope: object, messages: TarotMessages) -> str:
    if not isinstance(envelope, dict) or envelope.get("error") is not None:
        raise _invalid("Tarot provider returned an invalid envelope")
    choices = envelope.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise _invalid("Expected one Tarot completion")
    choice = choices[0]
    if choice.get("finish_reason") != "stop" or choice.get("error") is not None:
        raise _invalid("Tarot completion did not finish normally")
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise _invalid("Tarot completion does not contain text")
    try:
        value = json.loads(content, object_pairs_hook=_no_duplicate_keys)
    except (ValueError, RecursionError):
        raise _invalid("Invalid JSON in Tarot completion") from None
    if not isinstance(value, dict) or value.keys() != {"body"}:
        raise _invalid("Tarot completion must contain only body")
    body = value["body"]
    if not isinstance(body, str) or not body.strip():
        raise _invalid("Tarot completion body is empty or not text")
    try:
        body.encode("utf-8")
    except UnicodeError:
        raise _invalid("Tarot completion body is not valid UTF-8") from None
    common = messages.system.removesuffix(f"\n\n{messages.spread_block}")
    if _ROLE_MARKER.search(body) or any(block in body for block in (common, messages.spread_block)):
        raise _invalid("Tarot completion exposed service instructions")
    if _contains_input(body, messages.user):
        raise _invalid("Tarot completion exposed the serialized input")
    return body
