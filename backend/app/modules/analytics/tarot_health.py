"""Read-only operational snapshot of retained tarot records."""

from datetime import datetime, timedelta

from pydantic import BaseModel
from sqlalchemy import DateTime, bindparam, text
from sqlalchemy.ext.asyncio import AsyncSession


class TarotHealth(BaseModel):
    as_of: datetime
    daily_created: int
    question_created: int
    ready_attempts: int
    failed_attempts: int
    unknown_outcomes: int
    queued: int
    overdue_queued: int
    running: int
    expired_leases: int


_SNAPSHOT = text(
    """
    SELECT
        (SELECT count(*) FROM tarot_readings
         WHERE kind = 'daily' AND created_at >= :since AND created_at < :as_of) AS daily_created,
        (SELECT count(*) FROM tarot_readings
         WHERE kind = 'question' AND created_at >= :since AND created_at < :as_of) AS question_created,
        count(*) FILTER (WHERE state = 'ready' AND finished_at >= :since AND finished_at < :as_of)
            AS ready_attempts,
        count(*) FILTER (WHERE state = 'failed' AND finished_at >= :since AND finished_at < :as_of)
            AS failed_attempts,
        count(*) FILTER (WHERE state = 'failed' AND finished_at >= :since AND finished_at < :as_of
                         AND error_code = 'outcome_unknown') AS unknown_outcomes,
        count(*) FILTER (WHERE state = 'queued') AS queued,
        count(*) FILTER (WHERE state = 'queued' AND created_at < :overdue_before) AS overdue_queued,
        count(*) FILTER (WHERE state = 'running') AS running,
        count(*) FILTER (WHERE state = 'running' AND (lease_until IS NULL OR lease_until <= :as_of))
            AS expired_leases
    FROM tarot_attempts
    WHERE created_at < :as_of AND (state IN ('queued', 'running')
                                   OR (finished_at >= :since AND finished_at < :as_of))
    """
).bindparams(*(bindparam(name, type_=DateTime(timezone=True)) for name in ("as_of", "since", "overdue_before")))


async def read_tarot_health(db: AsyncSession, as_of: datetime) -> TarotHealth:
    params = {
        "as_of": as_of,
        "since": as_of - timedelta(hours=24),
        "overdue_before": as_of - timedelta(minutes=5),
    }
    row = (await db.execute(_SNAPSHOT, params)).mappings().one()
    return TarotHealth.model_validate({"as_of": as_of, **row})
