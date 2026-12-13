"""Explicit, owner-scoped retry of one saved interpretation."""

from datetime import datetime, timedelta
from hashlib import sha256
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.modules.tarot import repository, service
from app.modules.tarot.guidebook import GuidebookUnavailableError, canonical_json_bytes
from app.modules.tarot.interpret import pinned_messages
from app.modules.tarot.models import TarotAttempt, TarotJournal, TarotReading, TarotRequest
from app.modules.users.models import User


def retry_after(reading: TarotReading, attempt: TarotAttempt) -> datetime:
    after = (attempt.finished_at or reading.updated_at) + timedelta(seconds=30)
    if attempt.error_code == "outcome_unknown" and attempt.lease_until is not None:
        return max(after, attempt.lease_until)
    return after


async def retry_reading(
    db: AsyncSession,
    owner: UUID,
    reading_id: UUID,
    key: UUID,
    expected: int,
) -> tuple[tuple[TarotReading, TarotJournal, TarotAttempt], bool]:
    owner_lock = await db.scalar(
        select(User.id).where(User.id == owner, User.is_active, User.is_verified).with_for_update()
    )
    if owner_lock is None:
        raise service.AdmissionError(401, "not_authenticated")
    reading = await db.scalar(
        select(TarotReading)
        .where(TarotReading.id == reading_id, TarotReading.user_id == owner)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if reading is None:
        raise service.AdmissionError(404, "not_found")
    fingerprint = sha256(
        canonical_json_bytes(
            {
                "operation": "retry",
                "reading_id": str(reading_id),
                "expected_attempt": expected,
            }
        )
    ).digest()
    request = await db.get(TarotRequest, (owner, key))
    if request is not None and (
        request.operation != "retry" or request.reading_id != reading_id or request.payload_digest != fingerprint
    ):
        raise service.AdmissionError(409, "key_conflict")
    attempt = await db.scalar(
        select(TarotAttempt)
        .where(TarotAttempt.reading_id == reading_id, TarotAttempt.no == reading.active_no)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    journal = await db.get(TarotJournal, reading_id)
    if attempt is None or journal is None:
        raise service.AdmissionError(503, "storage_unavailable")
    if request is not None:
        return (reading, journal, attempt), False
    if reading.state != "failed" or attempt.state != "failed" or attempt.no != expected:
        raise service.AdmissionError(409, "retry_conflict")
    now = await repository.clock(db)
    available_at = retry_after(reading, attempt)
    if now < available_at:
        raise service.AdmissionError(429, "retry_wait", retry_after=available_at)
    if (
        not service.generation_enabled()
        or settings.LLM_TIMEOUT_SECONDS <= 0
        or (reading.provider, reading.model) != (settings.LLM_PROVIDER, settings.LLM_MODEL)
    ):
        raise service.AdmissionError(503, "generation_unavailable")
    try:
        pinned_messages(reading, attempt)
    except (GuidebookUnavailableError, ValueError, TypeError, RecursionError):
        raise service.AdmissionError(503, "generation_unavailable") from None

    number = attempt.no + 1
    successor = TarotAttempt(
        reading_id=reading_id,
        no=number,
        state="queued",
        next_enqueue_at=now,
        input_digest=reading.input_digest,
        created_at=now,
    )
    reading.active_no = number
    reading.state = "queued"
    reading.body = None
    reading.updated_at = now
    db.add_all(
        [
            successor,
            TarotRequest(
                user_id=owner,
                request_key=key,
                operation="retry",
                payload_digest=fingerprint,
                reading_id=reading_id,
                accepted_no=number,
                created_at=now,
            ),
        ]
    )
    await db.flush()
    return (reading, journal, successor), True
