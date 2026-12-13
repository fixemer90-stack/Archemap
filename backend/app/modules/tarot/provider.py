"""Single-attempt providers for Tarot, isolated from other report adapters."""

import json
from collections.abc import Awaitable, Callable

import httpx

from app.modules.analytics.usage_evidence import Provider
from app.modules.llm.exceptions import LLMProviderUnavailableError, LLMTimeoutError
from app.modules.llm.usage import track_http_attempt
from app.modules.tarot.prompts import TarotMessages
from app.modules.tarot.validation import decode_envelope, validate_completion

_ENDPOINTS: dict[Provider, str] = {
    "deepseek": "https://api.deepseek.com/chat/completions",
    "openrouter": "https://openrouter.ai/api/v1/chat/completions",
}


class TarotRequestTooLargeError(ValueError):
    """The serialized request exceeds the integration's configured budget."""


class TarotChatProvider:
    def __init__(
        self, provider: str, *, api_key: str, model: str, timeout_seconds: int, max_request_bytes: int
    ) -> None:
        if provider not in ("deepseek", "openrouter") or not api_key.strip() or not model.strip():
            raise LLMProviderUnavailableError("Tarot provider is not configured", code="llm_provider_unavailable")
        if timeout_seconds <= 0 or max_request_bytes <= 0:
            raise ValueError("Positive Tarot request budget and timeout required")
        self._provider: Provider = "deepseek" if provider == "deepseek" else "openrouter"
        self._api_key = api_key
        self._model = model
        self._timeout_seconds = timeout_seconds
        self._max_request_bytes = max_request_bytes

    async def generate(
        self,
        messages: TarotMessages,
        *,
        before_send: Callable[[httpx.Request], Awaitable[None]] | None = None,
    ) -> str:
        payload = {
            "model": self._model,
            "response_format": {"type": "json_object"},
            "messages": [
                {"role": "system", "content": messages.system},
                {"role": "user", "content": messages.user},
            ],
        }
        if self._provider == "deepseek":
            payload["thinking"] = {"type": "disabled"}
        content = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        if len(content) > self._max_request_bytes:
            raise TarotRequestTooLargeError("Tarot request exceeds the configured byte budget")
        headers = {"Authorization": f"Bearer {self._api_key}", "Content-Type": "application/json"}
        async with track_http_attempt(self._provider, self._model) as tracking:
            try:
                async with httpx.AsyncClient(
                    timeout=self._timeout_seconds,
                    event_hooks={"request": [tracking.admit] if before_send is None else [before_send, tracking.admit]},
                    follow_redirects=False,
                ) as client:
                    response = await client.post(_ENDPOINTS[self._provider], headers=headers, content=content)
                    tracking.received = True
                    response.raise_for_status()
            except httpx.TimeoutException as exc:
                raise LLMTimeoutError("Tarot provider request timed out", code="llm_timeout") from exc
            except httpx.HTTPStatusError as exc:
                tracking.error_response(exc.response)
                raise LLMProviderUnavailableError("Tarot provider HTTP error", code="llm_provider_unavailable") from exc
            except httpx.HTTPError as exc:
                raise LLMProviderUnavailableError(
                    "Tarot provider request failed", code="llm_provider_unavailable"
                ) from exc
            envelope = decode_envelope(response.content)
            tracking.response(envelope)
            result = validate_completion(envelope, messages)
            tracking.accepted = True
            return result
