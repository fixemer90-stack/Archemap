"""Storage invariants against the real, migrated E27 schema in a disposable DB."""

import os
from collections.abc import AsyncIterator
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.modules.analytics.tarot_health import read_tarot_health
from app.modules.profiles.models import PersonProfile
from app.modules.tarot.draw import draw
from app.modules.tarot.models import TarotAttempt, TarotContext, TarotJournal, TarotReading, TarotRequest
from app.modules.users.models import User

TS = datetime(2026, 1, 10, 9, tzinfo=UTC)
INPUT = sha256(b"synthetic snapshot").digest()


@pytest.fixture
async def tarot_session() -> AsyncIterator[AsyncSession]:
    url = os.environ.get("E27_STORAGE_TEST_URL")
    if not url:
        pytest.skip("Run the disposable PostgreSQL E27 storage rehearsal")
    parsed = make_url(url)
    socket = parsed.query.get("host", "")
    assert parsed.drivername == "postgresql+asyncpg" and parsed.host is None
    assert parsed.database is not None and parsed.database.startswith("e27_")
    assert isinstance(socket, str) and socket.startswith("/") and "/e27-" in socket
    engine = create_async_engine(parsed)
    try:
        async with async_sessionmaker(engine, expire_on_commit=False)() as session:
            row = (
                await session.execute(
                    text("SELECT current_database(), inet_server_addr(), version_num FROM alembic_version")
                )
            ).one()
            expected = "e27s080001" if os.environ.get("E27_MIGRATION_REHEARSAL") else "e29s040001"
            assert row == (parsed.database, None, expected)
            yield session
    finally:
        await engine.dispose()


async def _owner(s: AsyncSession) -> UUID:
    owner = User(email=f"e27-{uuid4()}@example.com", name="Tarot fixture", hashed_password="fixture-disabled")  # noqa: S106
    s.add(owner)
    await s.flush()
    return owner.id


async def _profile(s: AsyncSession, owner: UUID) -> UUID:
    row = PersonProfile(
        user_id=owner,
        name="Synthetic",
        birth_date=date(1990, 1, 1),
        birth_place="Fixture",
        latitude=0,
        longitude=0,
        timezone="UTC",
        birth_time_accuracy="unknown",
    )
    s.add(row)
    await s.flush()
    return row.id


def _reading(owner: UUID, *, state: str = "queued", kind: str = "question", offset: int = 0) -> TarotReading:
    id_ = uuid4()
    spread = "daily" if kind == "daily" else "situation"
    question = None if kind == "daily" else "Fixture question\n "
    return TarotReading(
        id=id_,
        user_id=owner,
        kind=kind,
        day_msk=TS.date() + timedelta(days=offset),
        question=question,
        question_digest=None if question is None else sha256(question.encode()).digest(),
        spread=spread,
        deck_version="deck-v1",
        draw_version="draw-v1",
        cards=draw(id_, spread),
        natal={"synthetic": True},
        context_version="ctx-fixture",
        guidebook_version="guidebook-2.2",
        resource_sha256="0" * 64,
        prompt_version="tarot-text-v2",
        provider="synthetic",
        model="fixture",
        input_digest=INPUT,
        state=state,
        active_no=1,
        body="Ready body" if state == "ready" else None,
    )


def _attempt(row: TarotReading, *, no: int = 1) -> TarotAttempt:
    return TarotAttempt(reading_id=row.id, no=no, state=row.state, next_enqueue_at=TS, input_digest=INPUT)


def _request(row: TarotReading, *, owner: UUID | None = None) -> TarotRequest:
    return TarotRequest(
        user_id=owner or row.user_id,
        request_key=uuid4(),
        operation=row.kind,
        reading_id=row.id,
        accepted_no=1,
        payload_digest=INPUT,
    )


async def test_tarot_health_recent_outcomes_and_current_backlog(tarot_session: AsyncSession) -> None:
    as_of = TS - timedelta(days=100)
    before = await read_tarot_health(tarot_session, as_of)
    assert before.model_dump(exclude={"as_of"}) == dict.fromkeys(before.model_dump(exclude={"as_of"}), 0)
    owner = await _owner(tarot_session)
    fixtures = [
        ("ready", "daily", timedelta(hours=24)),
        ("failed", "question", timedelta(minutes=10)),
        ("queued", "question", timedelta(days=2)),
        ("running", "question", timedelta(minutes=1)),
        ("failed", "question", timedelta(days=3)),
        ("queued", "question", timedelta(0)),
        ("queued", "question", timedelta(minutes=5)),
    ]
    for offset, (state, kind, age) in enumerate(fixtures):
        reading = _reading(owner, state=state, kind=kind, offset=offset)
        reading.created_at = as_of - age
        attempt = _attempt(reading)
        attempt.created_at = reading.created_at
        if state in {"ready", "failed"}:
            attempt.finished_at = reading.created_at + timedelta(seconds=5)
        if state == "failed":
            attempt.error_code = "outcome_unknown"
        if state == "running":
            attempt.lease_until = as_of
        tarot_session.add(reading)
        await tarot_session.flush()
        tarot_session.add(attempt)
        await tarot_session.flush()
    assert (await read_tarot_health(tarot_session, as_of)).model_dump() == {
        "as_of": as_of,
        "daily_created": 1,
        "question_created": 3,
        "ready_attempts": 1,
        "failed_attempts": 1,
        "unknown_outcomes": 1,
        "queued": 2,
        "overdue_queued": 1,
        "running": 1,
        "expired_leases": 1,
    }


async def _graph(s: AsyncSession, row: TarotReading, *, missing_attempt: bool = False) -> TarotJournal:
    s.add(row)
    await s.flush()
    journal = TarotJournal(reading_id=row.id)
    s.add_all([journal, _request(row)])
    if not missing_attempt:
        s.add(_attempt(row))
    await s.flush()
    return journal


def _context(owner: UUID, profile: UUID) -> TarotContext:
    return TarotContext(
        user_id=owner,
        profile_id=profile,
        source_digest=INPUT,
        source_key_version="fixture",
        engine_version="fixture",
        natal={"synthetic": True},
    )


async def test_commit_and_readback_separate_daily_slots_and_deferred_fk(tarot_session: AsyncSession) -> None:
    s = tarot_session
    owner, other = await _owner(s), await _owner(s)
    question = _reading(owner)
    journal = await _graph(s, question)
    daily = _reading(owner, kind="daily")
    await _graph(s, daily)
    await _graph(s, _reading(other))
    await s.commit()
    s.expunge_all()
    persisted_journal = await s.get(TarotJournal, journal.reading_id)
    persisted = await s.get(TarotReading, question.id)
    assert persisted_journal is not None
    assert (persisted_journal.note, persisted_journal.favorite, persisted_journal.revision) == (None, False, 1)
    assert persisted is not None and persisted.cards == question.cards and persisted.question == "Fixture question\n "
    assert await s.scalar(select(func.count()).select_from(TarotReading).where(TarotReading.user_id == owner)) == 2
    for missing in ("attempt", "injected"):
        failed = _reading(owner, offset=1)
        failed_id = failed.id
        await _graph(s, failed, missing_attempt=(missing == "attempt"))
        if missing == "attempt":
            with pytest.raises(IntegrityError, match="fk_tarot_readings_active_attempt"):
                await s.commit()
        await s.rollback()
        assert await s.get(TarotReading, failed_id) is None
        assert await s.get(TarotJournal, failed_id) is None
        assert (
            await s.scalar(select(func.count()).select_from(TarotAttempt).where(TarotAttempt.reading_id == failed_id))
            == 0
        )
        assert (
            await s.scalar(select(func.count()).select_from(TarotRequest).where(TarotRequest.reading_id == failed_id))
            == 0
        )
    assert await s.scalar(select(func.count()).select_from(TarotReading).where(TarotReading.user_id == owner)) == 2
    assert (
        await s.scalar(
            select(func.count())
            .select_from(TarotAttempt)
            .join(TarotReading, TarotAttempt.reading_id == TarotReading.id)
            .where(TarotReading.user_id == owner)
        )
        == 2
    )


async def test_constraints_for_foreign_request_duplicates_and_invalid_rows(tarot_session: AsyncSession) -> None:
    s = tarot_session
    owner, other = await _owner(s), await _owner(s)
    row = _reading(owner)
    await _graph(s, row)
    for bad, name in (
        (_reading(owner), "uq_tarot_readings_daily_slot"),
        (_attempt(row, no=2), "uq_tarot_attempts_active"),
        (_request(row, owner=other), "fk_tarot_requests_owner_reading"),
    ):
        with pytest.raises(IntegrityError, match=name), s.no_autoflush:
            async with s.begin_nested():
                s.add(bad)
                await s.flush()
    for field, value, name in (
        ("spread", "daily", "ck_tarot_readings_kind_spread_question"),
        ("cards", [], "ck_tarot_readings_cards_shape"),
        ("cards", {"x": 1}, "ck_tarot_readings_cards_shape"),
        ("body", "Premature", "ck_tarot_readings_state_body"),
        ("question", " \n\t", "ck_tarot_readings_kind_spread_question"),
    ):
        bad_reading = _reading(owner, offset=1)
        setattr(bad_reading, field, value)
        if field == "spread":
            # Keep card count valid so only the kind/spread check can fail.
            bad_reading.cards = [{**card} for card in draw(bad_reading.id, "daily")]
        with pytest.raises(IntegrityError, match=name):
            async with s.begin_nested():
                s.add(bad_reading)
                await s.flush()
    await s.commit()


async def test_cascades_are_owner_scoped_and_profile_deletion_only_clears_context(
    tarot_session: AsyncSession,
) -> None:
    s = tarot_session
    owner, other = await _owner(s), await _owner(s)
    owner_profile, other_profile = await _profile(s, owner), await _profile(s, other)
    s.add_all([_context(owner, owner_profile), _context(other, other_profile)])
    owners = [_reading(owner, state=state, offset=i) for i, state in enumerate(("ready", "queued", "failed"))]
    control = _reading(other, state="ready")
    for x in [*owners, control]:
        journal = await _graph(s, x)
        journal.note, journal.favorite = "Note", True
    await s.commit()
    await s.execute(delete(PersonProfile).where(PersonProfile.id == owner_profile))
    await s.commit()
    assert await s.get(TarotContext, (owner, owner_profile)) is None
    assert await s.get(TarotJournal, owners[0].id) is not None
    replacement = await _profile(s, owner)
    s.add(_context(owner, replacement))
    await s.flush()
    await s.execute(delete(User).where(User.id == owner))
    await s.commit()
    s.expunge_all()
    for reading_id in (r.id for r in owners):
        assert await s.get(TarotReading, reading_id) is None
        assert await s.get(TarotJournal, reading_id) is None
        assert not await s.scalar(
            select(func.count()).select_from(TarotAttempt).where(TarotAttempt.reading_id == reading_id)
        )
        assert not await s.scalar(
            select(func.count()).select_from(TarotRequest).where(TarotRequest.reading_id == reading_id)
        )
    assert await s.get(TarotContext, (owner, replacement)) is None
    assert await s.get(TarotContext, (other, other_profile)) is not None
    remaining = await s.get(TarotJournal, control.id)
    assert remaining is not None and remaining.note == "Note" and remaining.favorite
    remaining_reading = await s.get(TarotReading, control.id)
    assert remaining_reading is not None and remaining_reading.body == "Ready body"
    assert (
        await s.scalar(select(func.count()).select_from(TarotAttempt).where(TarotAttempt.reading_id == control.id)) == 1
    )
    assert (
        await s.scalar(select(func.count()).select_from(TarotRequest).where(TarotRequest.reading_id == control.id)) == 1
    )
