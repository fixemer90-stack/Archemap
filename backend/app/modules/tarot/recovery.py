"""Reconcile durable Tarot attempts without contacting the broker or provider."""

from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import and_, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.tarot import repository, service, worker
from app.modules.tarot.models import TarotAttempt, TarotReading
from app.modules.users.models import User

_MAX_BATCH = 100
_QUEUE_AGE = timedelta(minutes=5)
_ENQUEUE_DELAY = timedelta(seconds=60)


async def _candidates(db: AsyncSession, now: datetime, can_enqueue: bool) -> list[UUID]:
    queue_expired = TarotAttempt.created_at <= now - _QUEUE_AGE
    queued_due = or_(queue_expired, TarotAttempt.next_enqueue_at <= now) if can_enqueue else queue_expired
    ids = await db.scalars(
        select(TarotAttempt.id)
        .join(TarotReading, TarotReading.id == TarotAttempt.reading_id)
        .join(User, User.id == TarotReading.user_id)
        .where(
            User.is_active,
            User.is_verified,
            TarotAttempt.no == TarotReading.active_no,
            TarotAttempt.state == TarotReading.state,
            or_(
                and_(TarotAttempt.state == "queued", TarotAttempt.dispatch_at.is_(None), queued_due),
                and_(TarotAttempt.state == "running", TarotAttempt.lease_until <= now),
            ),
        )
        .order_by(TarotAttempt.created_at, TarotAttempt.id)
        .limit(_MAX_BATCH)
        # Lock only the owner here. Acquiring attempt/reading locks first would
        # invert the order against claim, settlement, retry or account deletion.
        .with_for_update(of=User, skip_locked=True)
    )
    return list(ids)


def _fail(reading: TarotReading, attempt: TarotAttempt, now: datetime, code: str) -> None:
    reading.state = attempt.state = "failed"
    reading.updated_at = attempt.finished_at = now
    attempt.error_code = code


async def collect_due(sessions: async_sessionmaker[AsyncSession]) -> list[UUID]:
    """Commit recovery/throttling, then return IDs the caller may publish."""
    due: list[UUID] = []
    async with sessions.begin() as db:
        can_enqueue = service.generation_enabled()
        ids = await _candidates(db, await repository.clock(db), can_enqueue)
        if ids:
            await db.execute(text("SET LOCAL synchronous_commit = on"))
        for attempt_id in ids:
            rows = await worker._locked(db, attempt_id)
            if rows is None:
                continue
            reading, attempt = rows
            now = await repository.clock(db)
            if reading.state != attempt.state:
                continue
            if attempt.state == "running":
                if attempt.lease_until is None or attempt.lease_until > now:
                    continue
                if attempt.dispatch_at is not None:
                    # No proof of the outcome. Keep the durable dispatch fence.
                    _fail(reading, attempt, now, "outcome_unknown")
                    continue
                reading.state = attempt.state = "queued"
                reading.updated_at = now
                attempt.lease_token = attempt.lease_until = None
                attempt.next_enqueue_at = now
            if attempt.state != "queued" or attempt.dispatch_at is not None:
                continue
            # The worker will not claim this same attempt beyond its original
            # cutoff; do not extend it by resetting created_at on recovery.
            if attempt.created_at <= now - _QUEUE_AGE:
                _fail(reading, attempt, now, "queue_timeout")
            elif can_enqueue and attempt.next_enqueue_at <= now:
                attempt.next_enqueue_at = now + _ENQUEUE_DELAY
                due.append(attempt.id)
    return due
