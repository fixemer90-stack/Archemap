"""Internal read-only incident feed. No delivery or transport dependencies."""

from datetime import UTC, datetime, timedelta
from hashlib import sha256
from typing import Annotated, Literal, get_args

from pydantic import AwareDatetime, BaseModel, ConfigDict, StringConstraints
from sqlalchemy import DateTime, String, column, select, table, text, tuple_
from sqlalchemy.ext.asyncio import AsyncEngine

_MAX_AGE = timedelta(hours=24)
_CURSOR_TTL = timedelta(minutes=5)
_MAX_PAGE_SIZE = 100

# Keep the projection independent of the application engine, settings/dotenv,
# and broader ORM registry so the restricted command can use its own DB role.
_SOURCE = table(
    "business_operator_messages",
    column("created_at", DateTime(timezone=True)),
    column("code", String),
    column("kind", String),
    schema="public",
)

NoticeCode = Literal["career_provider_degraded", "projection_backlog", "projector_stale"]
NoticeKind = Literal["opened", "resolved"]
NoticeID = Annotated[str, StringConstraints(pattern=r"^[0-9a-f]{64}$")]


class _FeedModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


class OperatorNotice(_FeedModel):
    notice_id: NoticeID
    code: NoticeCode
    kind: NoticeKind
    created_at: AwareDatetime
    expires_at: AwareDatetime


class OperatorNoticeCursor(_FeedModel):
    active_since: AwareDatetime
    through: AwareDatetime
    expires_at: AwareDatetime
    after_created_at: AwareDatetime
    after_code: NoticeCode
    after_kind: NoticeKind


class OperatorNoticePage(_FeedModel):
    status: Literal["ok", "disabled"]
    notices: tuple[OperatorNotice, ...] = ()
    next_cursor: OperatorNoticeCursor | None = None


def _now() -> datetime:
    return datetime.now(UTC)


async def read_operator_notice_page(
    engine: AsyncEngine,
    *,
    active_since: datetime,
    limit: int = 50,
    cursor: OperatorNoticeCursor | None = None,
    enabled: bool | None = None,
) -> OperatorNoticePage:
    """Read committed notices; an isolated operator process can pass its own flag."""
    if enabled is None:
        from app.config import settings

        enabled = settings.BUSINESS_HERMES_NOTICE_FEED_ENABLED
    if not enabled:
        return OperatorNoticePage(status="disabled")
    if type(limit) is not int or not 1 <= limit <= _MAX_PAGE_SIZE:
        raise ValueError("invalid notice page limit")
    if not isinstance(active_since, datetime) or active_since.utcoffset() is None:
        raise ValueError("notice activation requires a timezone-aware datetime")
    active_since = active_since.astimezone(UTC)
    now = _now()
    through = now
    expires_at = now + _CURSOR_TTL
    if cursor is not None:
        if cursor.active_since != active_since:
            raise ValueError("notice cursor scope mismatch")
        original_start = max(active_since, cursor.through - _MAX_AGE)
        if cursor.through > now or not original_start < cursor.after_created_at <= cursor.through:
            raise ValueError("invalid notice cursor window")
        through = cursor.through.astimezone(UTC)
        expires_at = through + _CURSOR_TTL
        if now >= expires_at or cursor.expires_at != expires_at:
            raise ValueError("notice cursor expired or has invalid expiry")

    source = _SOURCE.c
    # The producer's semantic key is (created_at, code, kind). Project only those
    # columns, collapsing duplicates even if separately inserted with noncanonical keys.
    code = source.code.collate("C")
    kind = source.kind.collate("C")
    query = (
        select(source.created_at, code, kind)
        .where(
            source.created_at > max(active_since, now - _MAX_AGE),
            source.created_at <= through,
            code.in_(get_args(NoticeCode)),
            kind.in_(get_args(NoticeKind)),
        )
        .distinct()
        .order_by(source.created_at, code, kind)
        .limit(limit + 1)
    )
    if cursor is not None:
        query = query.where(
            tuple_(source.created_at, code, kind) > (cursor.after_created_at, cursor.after_code, cursor.after_kind)
        )

    async with engine.begin() as conn:
        await conn.execute(text("SET TRANSACTION READ ONLY"))
        await conn.execute(text("SET LOCAL statement_timeout = '2s'"))
        rows = (await conn.execute(query)).tuples().all()

    notices = []
    for created_at, notice_code, notice_kind in rows[:limit]:
        created_at = created_at.astimezone(UTC)
        # Hash only bounded semantic fields; the storage key and payload are never fetched.
        identity = f"astrotype/operator-notice/v1:{notice_code}:{notice_kind}:{created_at.isoformat()}"
        notices.append(
            OperatorNotice(
                notice_id=sha256(identity.encode("ascii")).hexdigest(),
                code=notice_code,
                kind=notice_kind,
                created_at=created_at,
                expires_at=created_at + _MAX_AGE,
            )
        )

    next_cursor = None
    if len(rows) > limit:
        last = notices[-1]
        next_cursor = OperatorNoticeCursor(
            active_since=active_since,
            through=through,
            expires_at=expires_at,
            after_created_at=last.created_at,
            after_code=last.code,
            after_kind=last.kind,
        )
    return OperatorNoticePage(status="ok", notices=tuple(notices), next_cursor=next_cursor)
