"""Read-only aggregate for an explicitly selected cohort of accepted V3 jobs."""

from collections.abc import Collection
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.astrotype_v2.models import SelfAttemptV3 as Attempt
from app.modules.astrotype_v2.models import SelfJobV3 as Job
from app.modules.astrotype_v2.models import SelfPublicationV3 as Publication


@dataclass(frozen=True)
class SelfPilotMetrics:
    total: int
    first_pass: int
    text_latencies: tuple[timedelta, ...]

    @property
    def completed(self) -> int:
        return len(self.text_latencies)


async def self_pilot_metrics(db: AsyncSession, edition_ids: Collection[UUID]) -> SelfPilotMetrics:
    # A reclaimed lease without a durable send intent is not another provider attempt.
    retried = (
        select(Attempt.chapter_key)
        .where(Attempt.edition_id == Job.edition_id, Attempt.intent_at.is_not(None))
        .group_by(Attempt.stage, Attempt.chapter_key)
        .having(func.count() > 1)
        .exists()
    )
    # Both checkpoints are unique per edition; neither moves on redelivery or pointer changes.
    rows = await db.execute(
        select(Job.created_at, Publication.created_at, retried)
        .outerjoin(Publication, Publication.edition_id == Job.edition_id)
        .where(Job.edition_id.in_(edition_ids))
    )
    latencies = []
    total = first_pass = 0
    for started, published, had_retry in rows:
        total += 1
        if published is not None:
            latencies.append(published - started)
            if not had_retry:
                first_pass += 1
    return SelfPilotMetrics(total, first_pass, tuple(sorted(latencies)))
