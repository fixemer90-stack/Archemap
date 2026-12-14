"""Owner-scoped Tarot journal; no provider or queue dependencies."""

import hmac
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, literal, select, tuple_, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.modules.tarot import schemas
from app.modules.tarot.models import TarotJournal, TarotReading


class InvalidCursorError(ValueError):
    pass


class RevisionConflictError(Exception):
    pass


def _sign(owner: UUID, filter_by: schemas.JournalFilter, payload: str) -> str:
    data = f"tarot-journal:v1:{owner}:{filter_by}:{payload}".encode()
    return hmac.digest(settings.SECRET_KEY.encode(), data, "sha256").hex()


def _encode(owner: UUID, filter_by: schemas.JournalFilter, last: schemas.Summary) -> str:
    raw = f"{last.created_at.isoformat()}/{last.id}".encode()
    payload = urlsafe_b64encode(raw).decode("ascii")
    return f"{payload}.{_sign(owner, filter_by, payload)}"


def _decode(owner: UUID, filter_by: schemas.JournalFilter, cursor: str) -> tuple[datetime, UUID]:
    payload, signature = cursor.split(".", 1)
    if not hmac.compare_digest(signature.encode(), _sign(owner, filter_by, payload).encode()):
        raise ValueError("Invalid journal cursor")
    timestamp, reading_id = urlsafe_b64decode(payload).decode("ascii").split("/", 1)
    created_at = datetime.fromisoformat(timestamp)
    if created_at.tzinfo is None:
        raise ValueError("Journal cursor requires an aware timestamp")
    return created_at, UUID(reading_id)


async def page(
    db: AsyncSession, owner: UUID, filter_by: schemas.JournalFilter, limit: int, cursor: str | None
) -> schemas.JournalPage:
    reading = TarotReading
    query = (
        select(
            reading.id,
            reading.kind,
            reading.spread,
            reading.question,
            reading.day_msk,
            reading.created_at,
            reading.cards,
            reading.state,
            TarotJournal.favorite,
        )
        .join(TarotJournal, TarotJournal.reading_id == reading.id)
        .where(reading.user_id == owner)
    )
    if filter_by == "favorite":
        query = query.where(TarotJournal.favorite.is_(True))
    elif filter_by != "all":
        query = query.where(reading.kind == filter_by)
    if cursor is not None:
        try:
            created_at, reading_id = _decode(owner, filter_by, cursor)
        except ValueError:
            raise InvalidCursorError from None
        query = query.where(tuple_(reading.created_at, reading.id) < tuple_(literal(created_at), literal(reading_id)))
    query = query.order_by(reading.created_at.desc(), reading.id.desc()).limit(limit + 1)
    rows = (await db.execute(query)).mappings().all()
    items = [
        schemas.Summary.model_validate({**row, "cards": schemas.public_cards(row["cards"])}) for row in rows[:limit]
    ]
    next_cursor = _encode(owner, filter_by, items[-1]) if len(rows) > limit else None
    return schemas.JournalPage(items=items, next_cursor=next_cursor)


async def revise(
    db: AsyncSession, owner: UUID, reading_id: UUID, patch: schemas.JournalPatch
) -> schemas.Journal | None:
    owned = select(TarotReading.id).where(TarotReading.id == reading_id, TarotReading.user_id == owner).exists()
    journal = TarotJournal
    scope = (journal.reading_id == reading_id, owned)
    changed = patch.model_dump(include={"note", "favorite"}, exclude_unset=True)
    row = (
        (
            await db.execute(
                update(journal)
                .where(*scope, journal.revision == patch.revision)
                .values(**changed, revision=journal.revision + 1, updated_at=func.clock_timestamp())
                .returning(journal.revision, journal.note, journal.favorite)
            )
        )
        .mappings()
        .one_or_none()
    )
    if row is not None:
        return schemas.Journal.model_validate(row)
    if await db.scalar(select(journal.reading_id).where(*scope)) is not None:
        raise RevisionConflictError
    return None
