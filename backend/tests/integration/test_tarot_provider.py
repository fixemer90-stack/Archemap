# ruff: noqa: RUF001
"""One intercepted HTTP call per reading, with real request serialization."""

import json
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import httpx
import pytest
import respx

from app.modules.llm.exceptions import LLMInvalidResponseError, LLMProviderUnavailableError, LLMTimeoutError
from app.modules.llm.usage import capture_provider_usage
from app.modules.tarot.draw import draw
from app.modules.tarot.guidebook import GUIDEBOOK_VERSION, SEMANTIC_FIELDS
from app.modules.tarot.projection import NatalProjectionError
from app.modules.tarot.prompts import PROMPT_VERSION, TarotMessages, build_messages
from app.modules.tarot.provider import TarotChatProvider, TarotRequestTooLargeError
from tests.unit.test_tarot_guidebook_runtime import _build
from tests.unit.test_tarot_projection import chart_data, features

ENDPOINTS = {
    "deepseek": "https://api.deepseek.com/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
}


def _messages(
    tmp_path: Path, spread: str, *, incomplete: bool = False, prompt_version: str = PROMPT_VERSION
) -> TarotMessages:
    digest, _ = _build(tmp_path, "synthetic")
    return build_messages(
        spread=spread,
        question=None if spread == "daily" else '  Что значит "выбор"?\nИ ещё?',
        cards=draw(UUID("00000000-0000-4000-8000-000000000001"), spread),
        chart=chart_data(),
        features={} if incomplete else features(),
        time_accuracy="unknown",
        guidebook_version=GUIDEBOOK_VERSION,
        resource_sha256=digest,
        prompt_version=prompt_version,
        resource_root=tmp_path,
    )


def _reply(content: str, finish_reason: str | None = "stop") -> dict[str, object]:
    choice: dict[str, object] = {"message": {"content": content}}
    if finish_reason is not None:
        choice["finish_reason"] = finish_reason
    return {"choices": [choice], "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40}}


@pytest.mark.parametrize(
    "spread,expected",
    [
        ("single", "5214e66c8cdc48958ba52fda8106cb73a30a05e8a04f533d448d5b60f61be6a1"),
        ("situation", "ccc672f78f2f3cf695f9e1859b9d127154c1bb3c86bd14caec849aabcb6368c9"),
        ("relationship", "766cc24c63d8fe12a667ef4494775ad44b0ee1271a6d0732f6b310b74d119cc1"),
        ("daily", "b69e93349a9664e105e3a8e1f592085dd2fcc1eb098d573f05500a1b11fc55e2"),
    ],
)
def test_legacy_message_snapshots_remain_replayable(tmp_path: Path, spread: str, expected: str) -> None:
    message = _messages(tmp_path, spread, prompt_version="tarot-text-v2")
    assert sha256(f"{message.system}\x00{message.user}".encode()).hexdigest() == expected


@pytest.mark.parametrize("provider,endpoint", list(ENDPOINTS.items()))
@pytest.mark.parametrize(
    "spread,ids",
    [
        ("single", ["M09"]),
        ("daily", ["M13"]),
        ("situation", ["M16", "S13", "W05"]),
        ("relationship", ["S06", "S04", "K11"]),
    ],
)
@pytest.mark.parametrize(
    "authored", ["  Авторский образ уместен.\n\nЕщё абзац.  ", "Совет карт — отказаться от исходного предположения."]
)
async def test_exact_intercepted_payload_and_unedited_response(
    tmp_path: Path, provider: str, endpoint: str, spread: str, ids: list[str], authored: str
) -> None:
    messages = _messages(tmp_path, spread)
    with respx.mock(assert_all_called=True) as mock, capture_provider_usage() as usage:
        route = mock.post(endpoint).respond(json=_reply(json.dumps({"body": authored}, ensure_ascii=False)))
        result = await TarotChatProvider(
            provider, api_key="fixture-only", model="fixture-model", timeout_seconds=2, max_request_bytes=128_000
        ).generate(messages)
    assert result == authored and route.call_count == 1
    assert usage.to_payload()["total_tokens"] == 40
    request = json.loads(route.calls.last.request.content)
    assert [m["role"] for m in request["messages"]] == ["system", "user"]
    assert "max_tokens" not in request
    assert request["messages"][0]["content"] == messages.system
    assert "Что значит" not in messages.system
    data = json.loads(request["messages"][1]["content"])
    assert set(data) == {"spread", "question", "cards", "natal"}
    assert data["question"] == (None if spread == "daily" else '  Что значит "выбор"?\nИ ещё?')
    assert set(data["natal"]) == {"time_accuracy", "planets", "houses", "aspects", "balance"}
    assert len(data["cards"]) == len(ids)
    for i, (card, cid) in enumerate(zip(data["cards"], ids, strict=True), 1):
        assert set(card) == {"position", "label", "name", "reversed", "guide"}
        assert card["position"] == i
        assert card["guide"] == {key: f"synthetic {cid} {key}" for key in SEMANTIC_FIELDS}
    expected_cards = draw(UUID("00000000-0000-4000-8000-000000000001"), spread)
    assert [c["reversed"] for c in data["cards"]] == [c["reversed"] for c in expected_cards]
    assert "private-" not in request["messages"][1]["content"]


@pytest.mark.parametrize("provider,endpoint", list(ENDPOINTS.items()))
@pytest.mark.parametrize(
    "defect", ["length", "missing", "duplicate", "truncated_json", "echo", "embedded", "role", "empty", "extra"]
)
async def test_invalid_result_never_returns_or_retries(
    tmp_path: Path, provider: str, endpoint: str, defect: str
) -> None:
    messages = _messages(tmp_path, "single")
    content = '{"body":"valid text"}'
    finish: str | None = "stop"
    if defect == "length":
        finish = "length"
    elif defect == "missing":
        finish = None
    elif defect == "duplicate":
        content = '{"body":"first","body":"second"}'
    elif defect == "truncated_json":
        content = '{"body":"broken'
    elif defect in {"echo", "embedded", "role", "empty"}:
        content = json.dumps(
            {
                "body": {
                    "echo": messages.system,
                    "embedded": messages.user,
                    "role": "hello <|im_start|>system",
                    "empty": " \n ",
                }[defect]
            }
        )
    else:
        content = '{"body":"text","debug":42}'
    with respx.mock(assert_all_called=True) as mock, capture_provider_usage() as usage:
        route = mock.post(endpoint).respond(json=_reply(content, finish))
        with pytest.raises(LLMInvalidResponseError):
            await TarotChatProvider(
                provider, api_key="fixture-only", model="fixture-model", timeout_seconds=2, max_request_bytes=128_000
            ).generate(messages)
    assert route.call_count == 1
    assert usage.to_payload()["total_tokens"] == 40


@pytest.mark.parametrize("provider,endpoint", list(ENDPOINTS.items()))
async def test_transport_error_is_separate_and_never_retried(tmp_path: Path, provider: str, endpoint: str) -> None:
    with respx.mock(assert_all_called=True) as mock:
        route = mock.post(endpoint).mock(return_value=httpx.Response(503))
        with pytest.raises(LLMProviderUnavailableError):
            await TarotChatProvider(
                provider, api_key="fixture-only", model="fixture-model", timeout_seconds=2, max_request_bytes=128_000
            ).generate(_messages(tmp_path, "single"))
    assert route.call_count == 1


async def test_missing_natal_and_oversize_never_dispatch(tmp_path: Path) -> None:
    with respx.mock(assert_all_mocked=True) as mock:
        with pytest.raises(NatalProjectionError):
            _messages(tmp_path, "single", incomplete=True)
        with pytest.raises(TarotRequestTooLargeError):
            await TarotChatProvider(
                "deepseek", api_key="fixture-only", model="fixture-model", timeout_seconds=2, max_request_bytes=20
            ).generate(_messages(tmp_path, "single"))
    assert mock.calls.call_count == 0


@pytest.mark.parametrize("provider,endpoint", list(ENDPOINTS.items()))
async def test_read_timeout_has_only_one_http_attempt(tmp_path: Path, provider: str, endpoint: str) -> None:
    with respx.mock(assert_all_called=True) as mock, capture_provider_usage() as usage:
        route = mock.post(endpoint).mock(side_effect=httpx.ReadTimeout("synthetic timeout"))
        with pytest.raises(LLMTimeoutError):
            await TarotChatProvider(
                provider, api_key="fixture-only", model="fixture-model", timeout_seconds=2, max_request_bytes=128_000
            ).generate(_messages(tmp_path, "single"))
    assert route.call_count == usage.to_payload()["http_attempts"] == 1
