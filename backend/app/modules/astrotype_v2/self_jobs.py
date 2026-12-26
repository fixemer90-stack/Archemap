"""Short database transactions for Self V3. No provider I/O inside a transaction."""

from __future__ import annotations

from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.astrotype_v2.models import SelfAttemptV3 as Attempt
from app.modules.astrotype_v2.models import SelfEditionV3 as Edition


async def _lock(db: AsyncSession, eid: UUID) -> Edition | None:
    return await db.scalar(select(Edition).where(Edition.id == eid).with_for_update(key_share=True))


async def _now(db: AsyncSession) -> datetime:
    value: datetime = (await db.execute(select(func.clock_timestamp()))).scalar_one()
    return value


async def _history(db: AsyncSession, eid: UUID) -> list[Attempt]:
    return list(await db.scalars(select(Attempt).where(Attempt.edition_id == eid).order_by(Attempt.number)))


class Jobs:
    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self.factory = factory

    async def claim(self, eid: UUID, key: str) -> UUID | None:
        async with self.factory.begin() as db:
            ed = await _lock(db, eid)
            if not ed or (key and key not in ed.plan):
                return None
            history = await _history(db, eid)
            same = [a for a in history if a.chapter_key == key]
            if any(a.status not in ("failed", "cancelled") for a in same):
                return None
            token = uuid4()
            db.add(
                Attempt(
                    id=uuid4(),
                    edition_id=eid,
                    user_id=ed.user_id,
                    profile_id=ed.profile_id,
                    stage="chapter" if key else "synthesis",
                    chapter_key=key,
                    number=len(same) + 1,
                    status="running",
                    lease_token=token,
                    lease_until=await _now(db) + timedelta(seconds=60),
                )
            )
            return token
