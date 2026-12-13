"""Durable worker transitions. No broker or HTTP calls inside these transactions."""

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Literal
from uuid import UUID, uuid4

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.modules.tarot import repository, service
from app.modules.tarot.models import TarotAttempt, TarotReading
from app.modules.users.models import User

Failure = Literal["source_unavailable", "provider_error", "invalid_output", "outcome_unknown"]


@dataclass(frozen=True, slots=True)
class Lease:
    attempt_id: UUID
    token: UUID


async def _locked(db: AsyncSession, attempt_id: UUID) -> tuple[TarotReading, TarotAttempt] | None:
    # The first lookup resolves immutable routing only. Re-read all eligibility after locking.
    route = (
        await db.execute(
            select(TarotReading.user_id, TarotReading.id)
            .join(TarotAttempt, TarotAttempt.reading_id == TarotReading.id)
            .where(TarotAttempt.id == attempt_id)
        )
    ).one_or_none()
    if route is None:
        return None
    owner, reading_id = route
    user = await db.scalar(select(User.id).where(User.id == owner, User.is_active, User.is_verified).with_for_update())
    if user is None:
        return None
    reading = await db.scalar(
        select(TarotReading)
        .where(
            TarotReading.id == reading_id,
            TarotReading.user_id == owner,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if reading is None:
        return None
    attempt = await db.scalar(
        select(TarotAttempt)
        .where(
            TarotAttempt.id == attempt_id,
            TarotAttempt.reading_id == reading.id,
            TarotAttempt.no == reading.active_no,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    return (reading, attempt) if attempt is not None else None


async def claim(sessions: async_sessionmaker[AsyncSession], attempt_id: UUID) -> Lease | None:
    """The receipt is returned only after the claim commits."""
    async with sessions.begin() as db:
        rows = await _locked(db, attempt_id)
        if rows is None or not service.generation_enabled() or settings.LLM_TIMEOUT_SECONDS <= 0:
            return None
        reading, attempt = rows
        now = await repository.clock(db)
        if (
            reading.state != "queued"
            or attempt.state != "queued"
            or attempt.dispatch_at is not None
            or now >= attempt.created_at + timedelta(minutes=5)
        ):
            return None
        token = uuid4()
        attempt.lease_token = token
        attempt.lease_until = now + timedelta(seconds=settings.LLM_TIMEOUT_SECONDS + 60)
        reading.state = attempt.state = "running"
        reading.updated_at = now
    return Lease(attempt_id, token)


def _live(reading: TarotReading, attempt: TarotAttempt, lease: Lease, now: datetime) -> bool:
    return (
        reading.state == attempt.state == "running"
        and attempt.lease_token == lease.token
        and attempt.lease_until is not None
        and now < attempt.lease_until
    )


async def mark_dispatch(sessions: async_sessionmaker[AsyncSession], lease: Lease) -> bool:
    """Authorize one send per claim; a committed marker is not a provider receipt."""
    async with sessions.begin() as db:
        rows = await _locked(db, lease.attempt_id)
        if rows is None or not service.generation_enabled():
            return False
        reading, attempt = rows
        now = await repository.clock(db)
        if not _live(reading, attempt, lease, now) or attempt.dispatch_at is not None:
            return False
        # A visible asynchronous commit is not a durable no-resend fence.
        await db.execute(text("SET LOCAL synchronous_commit = on"))
        attempt.dispatch_at = now
    return True


async def settle(
    sessions: async_sessionmaker[AsyncSession],
    lease: Lease,
    *,
    body: str | None = None,
    failure: Failure | None = None,
    usage: dict[str, int] | None = None,
) -> bool:
    """Publish an already validated outcome, once, under the same active lease."""
    if (body is None) == (failure is None) or (body is not None and not body.strip()):
        raise ValueError("Exactly one result or failure is required")
    async with sessions.begin() as db:
        rows = await _locked(db, lease.attempt_id)
        if rows is None:
            return False
        reading, attempt = rows
        now = await repository.clock(db)
        if not _live(reading, attempt, lease, now):
            return False
        if (attempt.dispatch_at is None) != (failure == "source_unavailable"):
            return False
        await db.execute(text("SET LOCAL synchronous_commit = on"))
        reading.state = attempt.state = "ready" if body is not None else "failed"
        reading.body = body
        reading.updated_at = attempt.finished_at = now
        attempt.error_code = failure
        attempt.usage = usage
    return True
