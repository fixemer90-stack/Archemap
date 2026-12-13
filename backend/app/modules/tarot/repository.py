"""Owner-scoped lookups for the Tarot read surface."""

from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.profiles.models import PersonProfile
from app.modules.tarot.models import TarotAttempt, TarotJournal, TarotReading


async def clock(db: AsyncSession) -> datetime:
    now = await db.scalar(select(func.clock_timestamp()))
    if not isinstance(now, datetime) or now.tzinfo is None:
        raise RuntimeError("Invalid database clock")
    return now


async def owner_profiles(db: AsyncSession, owner: UUID) -> list[PersonProfile]:
    rows = await db.scalars(select(PersonProfile).where(PersonProfile.user_id == owner).order_by(PersonProfile.id))
    return list(rows)


async def owned_reading(
    db: AsyncSession, owner: UUID, reading_id: UUID
) -> tuple[TarotReading, TarotJournal, TarotAttempt] | None:
    row = (
        await db.execute(
            select(TarotReading, TarotJournal, TarotAttempt)
            .join(TarotJournal, TarotJournal.reading_id == TarotReading.id)
            .join(
                TarotAttempt, (TarotAttempt.reading_id == TarotReading.id) & (TarotAttempt.no == TarotReading.active_no)
            )
            .where(TarotReading.id == reading_id, TarotReading.user_id == owner)
        )
    ).one_or_none()
    return None if row is None else (row[0], row[1], row[2])
