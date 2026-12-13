"""One provider request from the accepted, version-pinned snapshot."""

import asyncio
from hmac import compare_digest
from uuid import UUID

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.modules.llm.exceptions import LLMInvalidResponseError, LLMProviderUnavailableError, LLMTimeoutError
from app.modules.llm.http_dispatch import guard_llm_http_request
from app.modules.llm.usage import capture_provider_usage
from app.modules.tarot import service, worker
from app.modules.tarot.guidebook import GuidebookUnavailableError
from app.modules.tarot.models import TarotAttempt, TarotReading
from app.modules.tarot.prompts import TarotMessages, TarotPromptError, build_saved_messages
from app.modules.tarot.provider import TarotChatProvider, TarotRequestTooLargeError

MAX_REQUEST_BYTES = 64 * 1024


class DispatchDeniedError(Exception):
    """The provider transport was not admitted."""


def pinned_messages(reading: TarotReading, attempt: TarotAttempt) -> TarotMessages:
    if reading.context_version != service.CONTEXT_VERSION:
        raise TarotPromptError("Unsupported saved projection")
    messages = build_saved_messages(
        spread=reading.spread,
        question=reading.question,
        cards=reading.cards,
        natal=reading.natal,
        guidebook_version=reading.guidebook_version,
        resource_sha256=reading.resource_sha256,
        prompt_version=reading.prompt_version,
    )
    digest = service.fingerprint_input(
        messages, reading.guidebook_version, reading.resource_sha256, reading.prompt_version
    )
    if not compare_digest(digest, reading.input_digest) or not compare_digest(digest, attempt.input_digest):
        raise TarotPromptError("Saved input does not match its pin")
    return messages


async def interpret(sessions: async_sessionmaker[AsyncSession], attempt_id: UUID) -> None:
    lease = await worker.claim(sessions, attempt_id)
    if lease is None:
        return
    try:
        async with sessions() as db:
            attempt = await db.get(TarotAttempt, attempt_id)
            reading = await db.get(TarotReading, attempt.reading_id) if attempt is not None else None
            if reading is None or attempt is None:
                return
            if (reading.provider, reading.model) != (settings.LLM_PROVIDER, settings.LLM_MODEL):
                raise TarotPromptError("Pinned provider or model unavailable")
            messages = pinned_messages(reading, attempt)
            timeout = settings.LLM_TIMEOUT_SECONDS
            provider = TarotChatProvider(
                reading.provider,
                api_key=settings.LLM_API_KEY,
                model=reading.model,
                timeout_seconds=timeout,
                max_request_bytes=MAX_REQUEST_BYTES,
            )
    except (GuidebookUnavailableError, LLMProviderUnavailableError, ValueError, TypeError, RecursionError):
        await worker.settle(sessions, lease, failure="source_unavailable")
        return

    marked = False

    async def before_send(request: httpx.Request) -> None:
        nonlocal marked
        await guard_llm_http_request(request)
        if not await worker.mark_dispatch(sessions, lease):
            raise DispatchDeniedError()
        marked = True

    body = None
    failure: worker.Failure | None = None
    with capture_provider_usage() as usage:
        try:
            async with asyncio.timeout(timeout):
                body = await provider.generate(messages, before_send=before_send)
        except DispatchDeniedError:
            return  # Disabled or a lost lease; reconciliation owns this state.
        except TarotRequestTooLargeError:
            failure = "source_unavailable"
        except LLMInvalidResponseError:
            failure = "invalid_output"
        except (LLMTimeoutError, TimeoutError):
            if not marked:
                return  # Marker may have committed even if the caller did not see its receipt.
            failure = "outcome_unknown"
        except LLMProviderUnavailableError as exc:
            failure = "provider_error" if isinstance(exc.__cause__, httpx.HTTPStatusError) else "outcome_unknown"
    await worker.settle(sessions, lease, body=body, failure=failure, usage=usage.to_payload())
