"""Short database transactions for Self V3. No provider I/O inside a transaction."""

from __future__ import annotations

import secrets
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2.models import SelfAttemptV3 as Attempt
from app.modules.astrotype_v2.models import SelfChapterV3, SelfSynthesisV3
from app.modules.astrotype_v2.models import SelfEditionV3 as Edition
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.segment_inputs import self_packet


async def _lock(db: AsyncSession, eid: UUID) -> Edition | None:
    ed: Edition | None = await db.scalar(select(Edition).where(Edition.id == eid).with_for_update(key_share=True))
    return ed


async def _now(db: AsyncSession) -> datetime:
    value: datetime = (await db.execute(select(func.clock_timestamp()))).scalar_one()
    return value


async def _history(db: AsyncSession, eid: UUID) -> list[Attempt]:
    return list(await db.scalars(select(Attempt).where(Attempt.edition_id == eid).order_by(Attempt.number)))


async def _owned(db: AsyncSession, ed: Edition, key: str, token: UUID) -> Attempt | None:
    row = await db.scalar(
        select(Attempt)
        .where(
            Attempt.edition_id == ed.id,
            Attempt.chapter_key == key,
            Attempt.lease_token == token,
            Attempt.status == "running",
        )
        .with_for_update()
    )
    if row and row.lease_until and row.lease_until > await _now(db):
        return row
    return None


async def _request(db: AsyncSession, ed: Edition, key: str) -> ll.SelfRequest:
    repo = AstrotypeV2Repository(db)
    if key:
        accepted = await repo.load_self_synthesis(user_id=ed.user_id, profile_id=ed.profile_id, edition_id=ed.id)
        if not accepted:
            raise ValueError("missing_synthesis")
        return ll.self_request(accepted, key)
    source = await repo.load_self_edition(user_id=ed.user_id, profile_id=ed.profile_id, edition_id=ed.id)
    if not source:
        raise ValueError("missing_self_edition")
    first = (await _history(db, ed.id))[0]
    packet = self_packet(
        source.snapshot_id,
        source.facts,
        source.limitations,
        scope=(first.usage or {})["scope"],
        proof_snapshot=source.chart,
    )
    return ll.self_request(packet)


def _recover(history: list[Attempt], now: datetime) -> None:
    for row in history:
        if row.status == "running" and (not row.lease_until or row.lease_until <= now):
            row.status = "unknown" if row.intent_at else "cancelled"
            row.error_code = "outcome_unknown" if row.intent_at else "lease_expired"


class Jobs:
    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self.factory = factory

    async def claim(self, eid: UUID, key: str) -> UUID | None:
        async with self.factory.begin() as db:
            ed = await _lock(db, eid)
            if not ed or (key and key not in ed.plan):
                return None
            if bool(key) != bool(await db.scalar(select(SelfSynthesisV3.id).where(SelfSynthesisV3.edition_id == eid))):
                return None
            history = await _history(db, eid)
            _recover(history, await _now(db))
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
                    usage=None if key else {"scope": secrets.token_hex(8)},
                    lease_until=await _now(db) + timedelta(seconds=60),
                )
            )
            return token

    async def intent(self, eid: UUID, key: str, token: UUID) -> ll.SelfRequest | None:
        async with self.factory.begin() as db:
            await db.execute(text("SET LOCAL synchronous_commit = on"))
            ed = await _lock(db, eid)
            if not ed:
                return None
            row = await _owned(db, ed, key, token)
            if not row or row.intent_at:
                return None
            request = await _request(db, ed, key)
            now = await _now(db)
            if not row.lease_until or row.lease_until <= now:
                return None
            row.intent_at = now
            return request

    async def fail(self, eid: UUID, key: str, token: UUID, *, unknown: bool, code: str) -> bool:
        async with self.factory.begin() as db:
            ed = await _lock(db, eid)
            if not ed:
                return False
            row = await _owned(db, ed, key, token)
            if not row or not row.intent_at:
                return False
            row.status = "unknown" if unknown else "failed"
            row.error_code = "outcome_unknown" if unknown else code
            return True

    async def finish(self, eid: UUID, key: str, token: UUID, result: ll.SelfChapter | ll.AcceptedSelf) -> bool:
        async with self.factory.begin() as db:
            ed = await _lock(db, eid)
            if not ed:
                return False
            row = await _owned(db, ed, key, token)
            if not row or not row.intent_at:
                return False
            row.status = "succeeded"
            await db.flush()
            if isinstance(result, ll.AcceptedSelf):
                if key or result.packet != (await _request(db, ed, key)).source:
                    raise ValueError("wrong_self_source")
                await AstrotypeV2Repository(db).save_self_synthesis(
                    user_id=ed.user_id, profile_id=ed.profile_id, edition_id=eid, attempt_id=row.id, accepted=result
                )
            else:
                if not key or result.key != key:
                    raise ValueError("wrong_self_chapter")
                db.add(
                    SelfChapterV3(
                        user_id=ed.user_id,
                        profile_id=ed.profile_id,
                        edition_id=eid,
                        attempt_id=row.id,
                        stage="chapter",
                        chapter_key=key,
                        body=result.body,
                        provenance={"snapshot": str(ed.snapshot_id), "plan": ed.plan_version},
                    )
                )
            await db.flush()
            if not row.lease_until or row.lease_until <= await _now(db):
                await db.rollback()
                return False
            return True
