"""Real PostgreSQL proofs; TEST_DATABASE_URL must name a disposable database."""

import asyncio
import os
from collections.abc import AsyncGenerator, Callable
from datetime import UTC, date, datetime, time, timedelta
from decimal import Decimal
from unittest.mock import Mock
from uuid import UUID

import pytest
from sqlalchemy import Connection, event, func, select, text
from sqlalchemy.exc import DBAPIError, IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import NullPool

from app.config import settings
from app.core.exceptions import ValidationError
from app.infrastructure.timezone import TimezoneResolver
from app.modules.analytics.models import BusinessEvent, BusinessEventOutbox, SelfReadinessEvidence
from app.modules.analytics.overview import build_overview
from app.modules.analytics.repository import BusinessEventConflictError
from app.modules.analytics.schemas import BusinessEventInput, EventDetails, EventType, Mode, Product
from app.modules.analytics.self_readiness import observe_self_readiness, stage_self_readiness
from app.modules.analytics.service import claim_outbox, complete_outbox, emit_business_event, retry_outbox
from app.modules.astrotype_v2 import models as self_models
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.auth.models import EmailVerification, IdentityLink
from app.modules.auth.oauth.service import OAuthService
from app.modules.auth.service import AuthService
from app.modules.auth.verification import VerificationService
from app.modules.charts.models import ChartSnapshot
from app.modules.profiles.models import PersonProfile, ProfileActiveNatalReport, ProfileBirthDataRevision
from app.modules.profiles.refinement import BirthDataRefinementService, BirthDataRevisionCreateResult
from app.modules.profiles.schemas import BirthDataRefinementRequest
from app.modules.users.models import User
from tests.conftest import test_engine
from tests.conftest import test_session_factory as session_factory
from workers.tasks.astrotype_v2 import prepare_self_v3_chart

pytestmark = pytest.mark.skipif(
    os.getenv("E23_DISPOSABLE_TEST_DATABASES") != "1", reason="opt in only with dedicated E23 disposable databases"
)


@pytest.fixture
async def _setup_database() -> AsyncGenerator[None, None]:
    """Install only the fact, outbox and readiness tables in the disposable database."""
    metadata = BusinessEvent.metadata
    tables = tuple(
        metadata.tables[model.__tablename__] for model in (BusinessEvent, BusinessEventOutbox, SelfReadinessEvidence)
    )
    async with test_engine.begin() as conn:
        if await conn.scalar(text("SELECT current_database()")) != "e23_tests":
            pytest.fail("outbox fixture requires the dedicated e23_tests database")
        for table in tables:
            if await conn.scalar(text("SELECT to_regclass(:name)"), {"name": table.name}) is not None:
                pytest.fail("outbox fixture refuses existing analytics tables")
        await conn.run_sync(metadata.create_all, tables=tables, checkfirst=False)
    try:
        yield
    finally:
        async with test_engine.begin() as conn:
            await conn.run_sync(metadata.drop_all, tables=tables)


NOW = datetime(2026, 1, 1, tzinfo=UTC)
NO_LOGIN_HASH = "!"


def fact() -> BusinessEventInput:
    return BusinessEventInput(event_type=EventType.REGISTRATION_COMPLETED, entity_id=UUID(int=1), occurred_at=NOW)


@pytest.fixture
async def self_report_tables(registration_tables: None) -> AsyncGenerator[None, None]:
    metadata = self_models.NatalReport.metadata
    tables = (
        *(table for name, table in metadata.tables.items() if name.startswith(("astrotype_v2_", "self_v3_"))),
        self_models.self_generation_control,
        metadata.tables[ProfileActiveNatalReport.__tablename__],
        metadata.tables[ProfileBirthDataRevision.__tablename__],
    )
    async with test_engine.begin() as conn:
        await conn.run_sync(metadata.create_all, tables=tables, checkfirst=False)
    try:
        yield
    finally:
        async with test_engine.begin() as conn:
            await conn.run_sync(metadata.drop_all, tables=tables)


async def seed_self_owner(db: AsyncSession, owner: UUID, profile: UUID) -> None:
    db.add(User(id=owner, email="chart-owner@example.invalid", hashed_password="", is_verified=True))
    await db.flush()
    db.add(
        PersonProfile(
            id=profile,
            user_id=owner,
            name="Fixture",
            birth_date=date(1990, 1, 1),
            birth_time=time(12),
            birth_time_accuracy="exact",
            birth_place="Moscow",
            latitude=55.75,
            longitude=37.61,
            timezone="Europe/Moscow",
        )
    )
    await db.flush()


async def stage_historical_foundation(
    db: AsyncSession, owner: UUID, profile: UUID, generation: UUID, *, wall_clock: bool = False
) -> tuple[UUID, BusinessEventInput]:
    """Synthetic historical rows and their E23 fact, not a live Self producer."""
    repo = AstrotypeV2Repository(db)
    chart = await repo.add(
        self_models.NatalChart(
            user_id=owner,
            profile_id=profile,
            engine_version="fixture",
            input_hash="a" * 64,
            birth_datetime_utc=NOW,
            timezone="UTC",
            latitude=55.75,
            longitude=37.61,
        )
    )
    await repo.flush()
    report = await repo.add(
        self_models.NatalReport(
            chart_id=chart.id,
            generation_id=generation,
            deterministic_payload={"fixture": True},
        )
    )
    await repo.flush()
    await repo.add(
        self_models.NatalReportGeneration(
            generation_id=generation,
            user_id=owner,
            profile_id=profile,
            report_id=report.id,
            status=report.status,
        )
    )
    await repo.flush()
    occurred = (await db.execute(select(func.clock_timestamp()))).scalar_one() if wall_clock else report.created_at
    ready = BusinessEventInput(
        event_type=EventType.BASIC_REPORT_READY,
        entity_id=report.id,
        subject_id=owner,
        product=Product.SELF,
        occurred_at=occurred,
    )
    receipt = await emit_business_event(db, ready)
    assert receipt is not None
    await stage_self_readiness(db, event_id=receipt.id, report_id=report.id, owner_id=owner, generation_id=generation)
    return receipt.id, ready


@pytest.mark.usefixtures("self_report_tables")
@pytest.mark.parametrize("first_run", ["record", "chart-off", "monitoring-off", "rollback"])
async def test_natal_chart_creation_is_atomic_and_never_backfilled_on_reuse(
    monkeypatch: pytest.MonkeyPatch, first_run: str
) -> None:
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", first_run != "monitoring-off")
    monkeypatch.setattr(settings, "BUSINESS_NATAL_CHART_CAPTURE_ENABLED", first_run != "chart-off")
    owner, profile = UUID(int=51), UUID(int=52)
    async with session_factory.begin() as db:
        await seed_self_owner(db, owner, profile)
        if first_run == "rollback":
            await db.execute(text("ALTER TABLE business_event_outbox ADD CONSTRAINT reject_chart CHECK (false)"))

    async def prepare(db: AsyncSession) -> UUID:
        row = await db.get(PersonProfile, profile)
        assert row is not None
        chart = await prepare_self_v3_chart(repository=AstrotypeV2Repository(db), profile=row, user_id=owner)
        return chart.id

    async with session_factory() as db:
        if first_run == "rollback":
            with pytest.raises(IntegrityError, match="reject_chart"):
                await prepare(db)
            await db.commit()
            async with session_factory() as fresh:
                for model in (self_models.NatalChart, BusinessEvent, BusinessEventOutbox):
                    assert await fresh.scalar(select(func.count()).select_from(model)) == 0
            return
        chart_id = await prepare(db)
        async with session_factory() as fresh:
            assert await fresh.get(self_models.NatalChart, chart_id) is None
            assert await fresh.scalar(select(BusinessEvent.id)) is None
            assert await fresh.scalar(select(BusinessEventOutbox.id)) is None
        await db.commit()

    async def check_chart(chart_id: UUID, expected: int) -> None:
        async with session_factory() as fresh:
            repo = AstrotypeV2Repository(fresh)
            artifact = await repo.get_chart(chart_id)
            assert artifact is not None and artifact.user_id == owner
            assert await repo.list_planet_positions_for_chart(chart_id)
            assert await repo.list_houses_for_chart(chart_id)
            rows = (
                await fresh.execute(
                    select(BusinessEvent, BusinessEventOutbox)
                    .join(BusinessEventOutbox, BusinessEventOutbox.event_id == BusinessEvent.id)
                    .where(BusinessEvent.event_type == "natal_chart_created", BusinessEvent.entity_id == chart_id)
                )
            ).all()
            for fact, _outbox in rows:
                assert (fact.entity_id, fact.subject_id) == (chart_id, artifact.user_id)
                assert (fact.product, fact.mode, fact.details, fact.source_id) == ("self", "unknown", {}, None)
                assert fact.semantic_key == f"v1:natal_chart_created:{chart_id}:-"
                assert artifact.created_at <= fact.occurred_at <= fact.created_at
            assert len(rows) == expected

    expected = int(first_run == "record")
    await check_chart(chart_id, expected)
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", True)
    monkeypatch.setattr(settings, "BUSINESS_NATAL_CHART_CAPTURE_ENABLED", True)
    async with session_factory.begin() as one, session_factory.begin() as two:
        assert tuple(await asyncio.gather(prepare(one), prepare(two))) == (chart_id, chart_id)
    await check_chart(chart_id, expected)
    async with session_factory.begin() as db:
        row = await db.get(PersonProfile, profile)
        assert row is not None
        row.birth_time = time(14)
        await db.flush()
        corrected = await prepare(db)
    assert corrected != chart_id
    await check_chart(corrected, 1)
    async with session_factory() as fresh:
        assert await fresh.scalar(select(func.count()).select_from(self_models.NatalChart)) == 2
        for table in (BusinessEvent, BusinessEventOutbox):
            assert await fresh.scalar(select(func.count()).select_from(table)) == expected + 1


@pytest.mark.usefixtures("self_report_tables")
async def test_historical_self_outbox_rejection_rolls_back_foundation() -> None:
    owner, profile = UUID(int=11), UUID(int=12)
    async with session_factory.begin() as db:
        await seed_self_owner(db, owner, profile)
        await db.execute(text("ALTER TABLE business_event_outbox ADD CONSTRAINT reject_self CHECK (false)"))
    async with session_factory() as db:
        with pytest.raises(IntegrityError, match="reject_self"):
            await stage_historical_foundation(db, owner, profile, UUID(int=13))
        await db.commit()
    async with session_factory() as fresh:
        for model in (
            self_models.NatalChart,
            self_models.NatalReport,
            self_models.NatalReportGeneration,
            BusinessEvent,
            BusinessEventOutbox,
            SelfReadinessEvidence,
        ):
            assert await fresh.scalar(select(func.count()).select_from(model)) == 0


@pytest.mark.usefixtures("self_report_tables")
@pytest.mark.parametrize("outcome", [EventType.REPORT_READY, EventType.REPORT_PARTIAL, EventType.REPORT_FAILED])
@pytest.mark.parametrize("reject", [True, False])
async def test_historical_self_outbox_transaction_boundaries(
    monkeypatch: pytest.MonkeyPatch, outcome: EventType, reject: bool
) -> None:
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", True)
    owner, profile, generation = UUID(int=11), UUID(int=12), UUID(int=13)
    async with session_factory.begin() as db:
        await seed_self_owner(db, owner, profile)
        event_id, ready = await stage_historical_foundation(db, owner, profile, generation)
    assert await observe_self_readiness(session_factory, event_id=event_id) == 1
    if reject:
        async with session_factory.begin() as db:
            await db.execute(
                text("ALTER TABLE business_event_outbox ADD CONSTRAINT reject_self CHECK (false) NOT VALID")
            )
    status = {
        EventType.REPORT_READY: "complete",
        EventType.REPORT_PARTIAL: "partial",
        EventType.REPORT_FAILED: "narrative_failed",
    }[outcome]
    async with session_factory() as db:
        repo = AstrotypeV2Repository(db)
        report = await repo.get_report_for_generation(generation_id=generation, user_id=owner, profile_id=profile)
        assert report is not None and report.id == ready.entity_id and report.deterministic_payload
        assert await repo.get_report_for_user(report_id=report.id, user_id=UUID(int=99), profile_id=profile) is None
        report.status = status
        await repo.flush()
        await db.refresh(report)
        terminal = BusinessEventInput(
            event_type=outcome,
            entity_id=generation if outcome == EventType.REPORT_FAILED else report.id,
            subject_id=owner,
            product=Product.SELF,
            occurred_at=report.updated_at,
        )
        if reject:
            with pytest.raises(IntegrityError, match="reject_self"):
                await emit_business_event(db, terminal)
        else:
            assert await emit_business_event(db, terminal) is not None
        await db.commit()

    async def replay() -> UUID:
        async with session_factory.begin() as db:
            receipt = await emit_business_event(db, ready)
            assert receipt is not None
            return receipt.id

    assert tuple(await asyncio.gather(replay(), replay())) == (event_id, event_id)
    async with session_factory() as fresh:
        saved = await fresh.get(self_models.NatalReport, ready.entity_id)
        assert saved is not None and saved.status == ("deterministic_ready" if reject else status)
        proof = await fresh.get(SelfReadinessEvidence, event_id)
        assert proof is not None and proof.observed_at is not None
        events = (await fresh.scalars(select(BusinessEvent))).all()
        assert len(events) == (1 if reject else 2)
        assert set(await fresh.scalars(select(BusinessEventOutbox.event_id))) == {item.id for item in events}
        for item in events:
            expected = ready if item.id == event_id else terminal
            assert (item.event_type, item.entity_id, item.occurred_at) == (
                expected.event_type,
                expected.entity_id,
                expected.occurred_at,
            )
            assert (item.subject_id, item.product, item.details) == (owner, "self", {})


@pytest.mark.usefixtures("self_report_tables")
@pytest.mark.parametrize("enabled", [False, True])
@pytest.mark.parametrize(
    "scenario", ["accepted", "publish-error", "late-receipt", "concurrent-replay", "outbox-rejected"]
)
async def test_self_refinement_request_is_persisted_before_v3_dispatch(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, scenario: str
) -> None:
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", enabled)
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    monkeypatch.setattr(settings, "LLM_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_MODEL", "mock")
    owner, profile = UUID(int=21), UUID(int=22)
    async with session_factory.begin() as db:
        await seed_self_owner(db, owner, profile)
        await db.execute(self_models.self_generation_control.update().values(mode="v3_only"))
        if scenario == "outbox-rejected":
            await db.execute(text("ALTER TABLE business_event_outbox ADD CONSTRAINT reject_request CHECK (false)"))

    async def refine(db: AsyncSession) -> BirthDataRevisionCreateResult:
        service = BirthDataRefinementService(
            db, timezone_resolver=Mock(spec=TimezoneResolver), geocode_token_secret=settings.SECRET_KEY
        )
        return await service.create(
            user_id=owner,
            profile_id=profile,
            idempotency_key=UUID(int=23),
            request=BirthDataRefinementRequest(
                birth_time=time(13),
                birth_time_accuracy="exact",
                birth_place="Moscow",
                latitude=55.75,
                longitude=37.61,
                timezone="Europe/Moscow",
            ),
        )

    async def check_committed(expected: bool) -> None:
        async with session_factory() as db:
            assert await db.scalar(select(PersonProfile.birth_time)) == time(13 if expected else 12)
            assert await db.scalar(select(self_models.NatalReportGeneration.id)) is None
            for model in (
                ProfileBirthDataRevision,
                self_models.SelfJobV3,
                self_models.SelfSnapshotV3,
                self_models.SelfEditionV3,
                self_models.SelfQuotaDebitV3,
            ):
                assert await db.scalar(select(func.count()).select_from(model)) == int(expected)
            for table in (BusinessEvent, BusinessEventOutbox):
                assert await db.scalar(select(func.count()).select_from(table)) == int(enabled and expected)
            if expected:
                revision = (await db.scalars(select(ProfileBirthDataRevision))).one()
                job = (await db.scalars(select(self_models.SelfJobV3))).one()
                assert revision.generation_id is None and revision.self_job_id == job.id
                if enabled:
                    event = (await db.scalars(select(BusinessEvent))).one()
                    assert (event.event_type, event.entity_id, event.subject_id, event.product, event.details) == (
                        "report_requested",
                        job.id,
                        owner,
                        "self",
                        {},
                    )
                    assert event.occurred_at == revision.created_at
                    assert await db.scalar(select(BusinessEventOutbox.event_id)) == event.id

    async with session_factory() as db:
        if enabled and scenario == "outbox-rejected":
            with pytest.raises(IntegrityError, match="reject_request"):
                await refine(db)
            await db.commit()
            await check_committed(False)
            return
        accepted = await refine(db)
        assert accepted.created
        await check_committed(False)
        await db.commit()
    await check_committed(True)

    async def replay() -> None:
        async with session_factory.begin() as db:
            result = await refine(db)
            assert not result.created and result.revision.id == accepted.revision.id

    if scenario == "concurrent-replay":
        await asyncio.gather(replay(), replay())
    sent: list[UUID] = []

    async def send(edition: UUID) -> None:
        await check_committed(True)
        async with session_factory.begin() as observer:
            repo = AstrotypeV2Repository(observer)
            assert await repo.claim_self_dispatch() is None
            job = (await observer.scalars(select(self_models.SelfJobV3))).one()
            assert job.edition_id == edition and job.dispatch_token is not None and job.dispatched_at is None
            if scenario == "late-receipt" and not sent:
                assert await repo.requeue_self_job(edition)
        sent.append(edition)
        if scenario == "publish-error" and len(sent) == 1:
            raise RuntimeError("delivery failed")

    async with session_factory() as db:
        dispatch = AstrotypeV2Repository(db).dispatch_self_job
        if scenario == "publish-error":
            with pytest.raises(RuntimeError, match="delivery failed"):
                await dispatch(send)
        elif scenario == "late-receipt":
            assert await dispatch(send) == sent[0]
        assert await dispatch(send) == sent[0]
        assert await dispatch(send) is None
    assert sent == [sent[0]] * (2 if scenario in {"publish-error", "late-receipt"} else 1)
    await replay()
    await check_committed(True)
    async with session_factory() as db:
        assert await db.scalar(select(self_models.SelfJobV3.dispatched_at)) is not None


@pytest.fixture
async def registration_tables(_setup_database: None) -> AsyncGenerator[None, None]:
    metadata = User.metadata
    tables = tuple(
        metadata.tables[model.__tablename__]
        for model in (User, PersonProfile, ChartSnapshot, EmailVerification, IdentityLink)
    )
    async with test_engine.begin() as conn:
        await conn.run_sync(metadata.create_all, tables=tables, checkfirst=False)
    try:
        yield
    finally:
        async with test_engine.begin() as conn:
            await conn.run_sync(metadata.drop_all, tables=tables)


@pytest.mark.usefixtures("registration_tables")
@pytest.mark.parametrize("enabled,fail_outbox", [(False, False), (True, False), (True, True)])
async def test_registration_and_analytics_commit_together(
    monkeypatch: pytest.MonkeyPatch, enabled: bool, fail_outbox: bool
) -> None:
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", enabled)
    monkeypatch.setattr(settings, "AUTO_VERIFY_EMAIL", True)
    async with session_factory() as session:
        if fail_outbox:
            await session.execute(
                text("ALTER TABLE business_event_outbox ADD CONSTRAINT t03_reject_queue CHECK (false)")
            )
            await session.commit()
        signup = AuthService(session).register(
            "fixture@example.com",
            "fixture-password",
            "Fixture",
            date(1990, 5, 15),
            "Москва",
            55.75,
            37.61,
            "Europe/Moscow",
        )
        if fail_outbox:
            with pytest.raises(IntegrityError):
                await signup
        else:
            await signup
        await session.commit()

    async with session_factory() as fresh:
        users = (await fresh.scalars(select(User))).all()
        events = (await fresh.scalars(select(BusinessEvent))).all()
        account_count = 0 if fail_outbox else 1
        assert len(users) == account_count
        assert await fresh.scalar(select(func.count()).select_from(PersonProfile)) == account_count
        assert await fresh.scalar(select(func.count()).select_from(ChartSnapshot)) == account_count
        event_count = 1 if enabled and not fail_outbox else 0
        assert len(events) == event_count
        assert await fresh.scalar(select(func.count()).select_from(BusinessEventOutbox)) == event_count
        if event_count:
            assert events[0].entity_id == users[0].id
            assert events[0].occurred_at == users[0].created_at
            assert events[0].details == {"registration_method": "email"}


@pytest.mark.usefixtures("registration_tables")
@pytest.mark.parametrize("enabled", [False, True])
async def test_oauth_emits_only_for_new_account(monkeypatch: pytest.MonkeyPatch, enabled: bool) -> None:
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", enabled)
    async with session_factory() as session:
        new = await OAuthService(session)._find_or_create_user("yandex", "provider-1", "new@example.com", "Name", None)
        await session.commit()
    async with session_factory() as session:
        returning = await OAuthService(session)._find_or_create_user(
            "yandex", "provider-1", "new@example.com", "Name", None
        )
        await session.commit()
        assert returning.id == new.id
    async with session_factory() as fresh:
        rows = (await fresh.scalars(select(BusinessEvent))).all()
        assert len(rows) == int(enabled)
        if enabled:
            assert rows[0].event_type == "registration_completed"
            assert rows[0].entity_id == new.id
            assert rows[0].occurred_at == new.created_at
            assert rows[0].details == {"registration_method": "oauth"}
        assert await fresh.scalar(select(func.count()).select_from(BusinessEventOutbox)) == int(enabled)


@pytest.mark.usefixtures("registration_tables")
@pytest.mark.parametrize("scenario", ["same-token", "race-oauth-link", "oauth-link-only"])
async def test_concurrent_verification_records_only_first_transition(
    monkeypatch: pytest.MonkeyPatch, scenario: str
) -> None:
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", True)
    async with session_factory() as session:
        user = User(email="existing@example.com", hashed_password="", is_verified=False)
        session.add(user)
        await session.flush()
        token = await VerificationService(session).create_verification(user.id)
        await session.commit()

    async def verify() -> bool:
        async with session_factory() as attempt:
            try:
                await VerificationService(attempt).verify_email(token)
            except ValidationError:
                await attempt.rollback()
                return False
            await attempt.commit()
            return True

    async def link() -> bool:
        async with session_factory() as attempt:
            linked = await OAuthService(attempt)._find_or_create_user("yandex", "provider-2", user.email, None, None)
            assert linked.id == user.id
            await attempt.commit()
            return True

    if scenario == "oauth-link-only":
        assert await link()
        assert await verify()  # An unused token may still be consumed, without another transition.
    else:
        race_oauth = scenario == "race-oauth-link"
        results = await asyncio.gather(verify(), link() if race_oauth else verify())
        assert sum(results) == (2 if race_oauth else 1)
    async with session_factory() as fresh:
        stored = await fresh.get(User, user.id)
        assert stored is not None and stored.is_verified
        row = (await fresh.scalars(select(BusinessEvent))).one()
        assert row.event_type == "account_verified"
        assert row.entity_id == user.id
        assert row.details == {}
        assert await fresh.scalar(select(func.count()).select_from(BusinessEventOutbox)) == 1


@pytest.mark.usefixtures("registration_tables")
async def test_failed_verification_outbox_does_not_consume_token(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", True)
    async with session_factory() as session:
        account = User(email="verify@example.com", hashed_password="", is_verified=False)
        session.add(account)
        await session.flush()
        account_id = account.id
        token = await VerificationService(session).create_verification(account_id)
        await session.execute(text("ALTER TABLE business_event_outbox ADD CHECK (false)"))
        await session.commit()
        with pytest.raises(IntegrityError):
            await VerificationService(session).verify_email(token)
        await session.commit()
    async with session_factory() as fresh:
        stored = await fresh.get(User, account_id)
        assert stored is not None and not stored.is_verified
        verification = (await fresh.scalars(select(EmailVerification))).one()
        assert verification.used_at is None
        assert await fresh.scalar(select(func.count()).select_from(BusinessEvent)) == 0
        assert await fresh.scalar(select(func.count()).select_from(BusinessEventOutbox)) == 0


@pytest.mark.usefixtures("_setup_database")
async def test_event_outbox_and_caller_mutation_rollback_together(db_session: AsyncSession) -> None:
    await db_session.execute(text("CREATE TABLE t02_caller_mutation (id integer PRIMARY KEY)"))
    await db_session.commit()
    await db_session.execute(text("INSERT INTO t02_caller_mutation VALUES (1)"))
    event = await emit_business_event(db_session, fact(), recorded_at=NOW)
    assert event is not None and event.id is not None
    assert await db_session.scalar(select(func.count()).select_from(BusinessEventOutbox)) == 1
    await db_session.rollback()
    async with session_factory() as fresh:
        assert await fresh.scalar(select(func.count()).select_from(BusinessEvent)) == 0
        assert await fresh.scalar(select(func.count()).select_from(BusinessEventOutbox)) == 0
        assert await fresh.scalar(text("SELECT count(*) FROM t02_caller_mutation")) == 0
        await fresh.execute(text("DROP TABLE t02_caller_mutation"))
        await fresh.commit()


@pytest.mark.usefixtures("_setup_database")
async def test_committing_sessions_deduplicate_and_conflict_without_changing_history() -> None:
    async def emit() -> tuple[UUID, datetime]:
        async with session_factory() as session:
            event = await emit_business_event(session, fact(), recorded_at=NOW)
            assert event is not None
            result = (event.id, event.created_at)
            await session.commit()
            return result

    results = await asyncio.gather(emit(), emit())
    assert results[0] == results[1]
    async with session_factory() as session:
        replay = await emit_business_event(session, fact(), recorded_at=NOW + timedelta(days=1))
        assert replay is not None
        assert (replay.id, replay.created_at) == results[0]
        await session.execute(text("CREATE TABLE t02_conflicting_caller_mutation (id integer PRIMARY KEY)"))
        changed = fact().model_copy(update={"mode": Mode.LIVE})
        with pytest.raises(BusinessEventConflictError, match=r"^business event identity conflicts with stored facts$"):
            await emit_business_event(session, changed, recorded_at=NOW)
        await session.commit()  # Catch-and-commit must not alter the event or outbox.
    async with session_factory() as session:
        assert await session.scalar(text("SELECT to_regclass('t02_conflicting_caller_mutation')")) is None
        events = (await session.scalars(select(BusinessEvent))).all()
        assert len(events) == 1
        assert events[0].mode == "unknown"
        assert events[0].created_at == NOW
        assert await session.scalar(select(func.count()).select_from(BusinessEventOutbox)) == 1


@pytest.mark.parametrize(
    "change",
    [
        {"mode": Mode.TEST},
        {"subject_id": UUID(int=2)},
        {"product": Product.SELF},
        {"occurred_at": NOW + timedelta(seconds=1)},
        {"details": EventDetails(input_tokens=2)},
    ],
)
@pytest.mark.usefixtures("_setup_database")
async def test_every_business_fact_is_immutable_on_catch_and_commit(change: dict[str, object]) -> None:
    original = BusinessEventInput(
        event_type=EventType.PROVIDER_USAGE_OBSERVED,
        entity_id=UUID(int=3),
        occurred_at=NOW,
        details=EventDetails(input_tokens=1),
    )
    async with session_factory() as session:
        first = await emit_business_event(session, original, recorded_at=NOW)
        assert first is not None
        event_id = first.id
        await session.commit()
    async with session_factory() as session:
        with pytest.raises(BusinessEventConflictError):
            await emit_business_event(session, original.model_copy(update=change), recorded_at=NOW)
        await session.commit()
    async with session_factory() as session:
        row = (await session.scalars(select(BusinessEvent))).one()
        assert row.id == event_id
        assert row.mode == "unknown"
        assert row.subject_id is None
        assert row.product is None
        assert row.occurred_at == NOW
        assert row.details == {"input_tokens": 1}
        assert await session.scalar(select(func.count()).select_from(BusinessEventOutbox)) == 1


@pytest.mark.usefixtures("_setup_database")
async def test_claim_contention_restart_and_fencing() -> None:
    async with session_factory() as session:
        await emit_business_event(session, fact(), recorded_at=NOW)
        await session.commit()
    async with session_factory() as first, session_factory() as second:
        claim = await claim_outbox(first, now=NOW, lease_seconds=10)
        assert claim is not None
        assert await claim_outbox(second, now=NOW, lease_seconds=10) is None
        await second.commit()
        await first.commit()
    async with session_factory() as restarted:
        assert await claim_outbox(restarted, now=NOW + timedelta(seconds=9), lease_seconds=10) is None
        replacement = await claim_outbox(restarted, now=NOW + timedelta(seconds=10), lease_seconds=10)
        assert replacement is not None
        assert replacement.outbox_id == claim.outbox_id
        assert replacement.token != claim.token
        await restarted.commit()
    async with session_factory() as stale:
        assert not await complete_outbox(stale, claim, now=NOW + timedelta(seconds=11))
        assert not await retry_outbox(stale, claim, now=NOW + timedelta(seconds=11), delay_seconds=1)
        assert await complete_outbox(stale, replacement, now=NOW + timedelta(seconds=11))
        assert not await complete_outbox(stale, replacement, now=NOW + timedelta(seconds=11))
        await stale.commit()
    async with session_factory() as fresh:
        row = (await fresh.scalars(select(BusinessEventOutbox))).one()
        assert row.status == "delivered"
        assert row.attempts == 2
        assert row.claim_token is None
        assert row.delivered_at == NOW + timedelta(seconds=11)
        assert await claim_outbox(fresh, now=NOW + timedelta(days=1), lease_seconds=10) is None


@pytest.mark.usefixtures("_setup_database")
async def test_retry_budget_delay_and_expired_completion() -> None:
    async with session_factory() as session:
        await emit_business_event(session, fact(), recorded_at=NOW)
        await session.commit()
    async with session_factory() as session:
        for invalid in (0, -1, 3601, True):
            with pytest.raises(ValueError):
                await claim_outbox(session, now=NOW, lease_seconds=invalid)
        with pytest.raises(ValueError):
            await claim_outbox(session, now=datetime(2026, 1, 1), lease_seconds=1)
        for attempt in range(10):
            clock = NOW + timedelta(seconds=attempt * 3)
            claim = await claim_outbox(session, now=clock, lease_seconds=2)
            assert claim is not None
            if attempt == 0:
                for invalid in (0, -1, 86401, True):
                    with pytest.raises(ValueError):
                        await retry_outbox(session, claim, now=clock, delay_seconds=invalid)
            if attempt == 9:
                assert not await complete_outbox(session, claim, now=clock + timedelta(seconds=2))
            else:
                assert await retry_outbox(session, claim, now=clock, delay_seconds=3)
                assert await claim_outbox(session, now=clock + timedelta(seconds=2), lease_seconds=2) is None
            await session.commit()
        assert await claim_outbox(session, now=NOW + timedelta(days=2), lease_seconds=2) is None
        row = (await session.scalars(select(BusinessEventOutbox))).one()
        assert row.attempts == 10
        assert row.status == "pending"


@pytest.mark.usefixtures("_setup_database")
@pytest.mark.parametrize("cancel_enqueue", [False, True], ids=["integrity-error", "cancelled"])
async def test_queue_failure_caught_then_commit_cannot_leave_an_orphan_event(cancel_enqueue: bool) -> None:
    def cancel_outbox_insert(_conn: Connection, _cursor: object, statement: str, *_args: object) -> None:
        if statement.startswith("INSERT INTO business_event_outbox "):
            raise asyncio.CancelledError

    async with session_factory() as session:
        if not cancel_enqueue:
            await session.execute(
                text("ALTER TABLE business_event_outbox ADD CONSTRAINT t02_reject_queue CHECK (false)")
            )
            await session.commit()
        await session.execute(text("CREATE TABLE t02_queue_failure_caller (id integer PRIMARY KEY)"))
        if cancel_enqueue:
            event.listen((await session.connection()).sync_connection, "before_cursor_execute", cancel_outbox_insert)
        with pytest.raises(asyncio.CancelledError if cancel_enqueue else IntegrityError):
            await emit_business_event(session, fact(), recorded_at=NOW)
        await session.commit()
    async with session_factory() as session:
        assert await session.scalar(text("SELECT to_regclass('t02_queue_failure_caller')")) is None
        assert await session.scalar(select(func.count()).select_from(BusinessEvent)) == 0
        assert await session.scalar(select(func.count()).select_from(BusinessEventOutbox)) == 0


@pytest.mark.usefixtures("_setup_database")
async def test_payment_binding_mismatch_aborts_caller_write() -> None:
    payment = BusinessEventInput(
        event_type=EventType.PAYMENT_CONFIRMED, entity_id=UUID(int=9), source_id=UUID(int=10), occurred_at=NOW
    )
    async with session_factory() as session:
        receipt = await emit_business_event(session, payment, recorded_at=NOW)
        assert receipt is not None
        await session.commit()
        assert await emit_business_event(session, payment, recorded_at=NOW) == receipt
        await session.execute(text("CREATE TABLE t02_payment_conflict_caller (id integer PRIMARY KEY)"))
        with pytest.raises(BusinessEventConflictError):
            await emit_business_event(session, payment.model_copy(update={"source_id": UUID(int=11)}), recorded_at=NOW)
        await session.commit()
    async with session_factory() as session:
        assert await session.scalar(text("SELECT to_regclass('t02_payment_conflict_caller')")) is None
        stored = (await session.scalars(select(BusinessEvent))).one()
        assert (stored.id, stored.source_id) == (receipt.id, payment.source_id)
        assert await session.scalar(select(func.count()).select_from(BusinessEventOutbox)) == 1


@pytest.mark.usefixtures("_setup_database")
async def test_replay_compares_database_json_not_mutated_identity_map() -> None:
    original = BusinessEventInput(
        event_type=EventType.PROVIDER_USAGE_OBSERVED,
        entity_id=UUID(int=9),
        occurred_at=NOW,
        details=EventDetails(input_tokens=1),
    )
    async with session_factory() as session:
        receipt = await emit_business_event(session, original, recorded_at=NOW)
        await session.commit()
        row = (await session.scalars(select(BusinessEvent))).one()
        row.details["input_tokens"] = 2
        assert await emit_business_event(session, original, recorded_at=NOW) == receipt
        with pytest.raises(BusinessEventConflictError):
            await emit_business_event(
                session, original.model_copy(update={"details": EventDetails(input_tokens=2)}), recorded_at=NOW
            )


@pytest.mark.usefixtures("_setup_database")
async def test_claim_rollback_does_not_consume_attempt_or_leave_valid_token() -> None:
    async with session_factory() as session:
        await emit_business_event(session, fact(), recorded_at=NOW)
        await session.commit()
        discarded = await claim_outbox(session, now=NOW, lease_seconds=10)
        assert discarded is not None
        await session.rollback()
    async with session_factory() as session:
        current = await claim_outbox(session, now=NOW, lease_seconds=10)
        assert current is not None
        assert current.token != discarded.token
        assert not await complete_outbox(session, discarded, now=NOW)
        assert await complete_outbox(session, current, now=NOW)
        await session.commit()
    async with session_factory() as session:
        row = (await session.scalars(select(BusinessEventOutbox))).one()
        assert row.attempts == 1
        assert row.status == "delivered"


MIGRATION_DATABASE_URL = os.getenv("BUSINESS_EVENT_MIGRATION_DATABASE_URL")


@pytest.fixture
async def migration_sessions() -> AsyncGenerator[async_sessionmaker[AsyncSession], None]:
    if MIGRATION_DATABASE_URL is None:
        pytest.skip("set BUSINESS_EVENT_MIGRATION_DATABASE_URL to a dedicated disposable migration database")
    engine = create_async_engine(MIGRATION_DATABASE_URL, poolclass=NullPool)
    async with engine.connect() as conn:
        if await conn.scalar(text("SELECT current_database()")) != "e23_migration":
            pytest.fail("migration test requires the dedicated e23_migration database")
        if await conn.scalar(text("SELECT current_schemas(false)")) != ["public"]:
            pytest.fail("migration test requires public as the only effective search path")
        if await conn.scalar(
            text("""
            SELECT EXISTS (SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
                           WHERE n.nspname !~ '^pg_' AND n.nspname <> 'information_schema')
        """)
        ):
            pytest.fail("migration test requires a database with no existing user relations")
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def migration(*arguments: str) -> tuple[int, str]:
    import sys

    assert MIGRATION_DATABASE_URL is not None
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        *arguments,
        env={**os.environ, "DATABASE_URL": MIGRATION_DATABASE_URL, "LLM_ENABLED": "false"},
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    output, _ = await asyncio.wait_for(process.communicate(), timeout=120)
    assert process.returncode is not None
    return process.returncode, output.decode()


async def test_migration_roundtrip_live_schema_parity_and_nonempty_guard(
    migration_sessions: async_sessionmaker[AsyncSession],
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from sqlalchemy import CheckConstraint, Connection, MetaData, Table, inspect

    session_factory = migration_sessions

    code, output = await migration("upgrade", "e23d7b001")
    assert code == 0, output

    def parity(connection: Connection, *, include_chart_fact: bool = False) -> None:
        connection.execute(text("CREATE SCHEMA t02_expected"))
        expected = MetaData(schema="t02_expected")
        for model in (BusinessEvent, BusinessEventOutbox, SelfReadinessEvidence):
            table = model.__table__
            assert isinstance(table, Table)
            reference_table = table.to_metadata(expected, schema="t02_expected")
            if model is BusinessEvent and not include_chart_fact:
                for constraint in tuple(reference_table.constraints):
                    if not isinstance(constraint, CheckConstraint):
                        continue
                    if constraint.name in {
                        "ck_business_events_natal_chart_created",
                        "ck_business_events_reader_action",
                    }:
                        reference_table.constraints.remove(constraint)
                    if constraint.name == "ck_business_events_type":
                        reference_table.constraints.remove(constraint)
                        reference_table.append_constraint(
                            CheckConstraint(
                                str(constraint.sqltext)
                                .replace(", 'natal_chart_created'", "")
                                .replace(", 'report_interaction'", ""),
                                name=constraint.name,
                            )
                        )
        expected.create_all(connection)
        inspector = inspect(connection)
        for model in (BusinessEvent, BusinessEventOutbox, SelfReadinessEvidence):
            table = model.__table__
            assert isinstance(table, Table)
            for actual, reference in zip(
                sorted(inspector.get_columns(table.name), key=lambda column: column["name"]),
                sorted(inspector.get_columns(table.name, schema="t02_expected"), key=lambda column: column["name"]),
                strict=True,
            ):
                assert (actual["name"], str(actual["type"]), actual["nullable"], actual["default"]) == (
                    reference["name"],
                    str(reference["type"]),
                    reference["nullable"],
                    reference["default"],
                )
            definitions = text(
                "SELECT c.conname, pg_get_constraintdef(c.oid) FROM pg_constraint c "
                "JOIN pg_class t ON t.oid = c.conrelid "
                "JOIN pg_namespace n ON n.oid = t.relnamespace "
                "WHERE t.relname = :table AND n.nspname = :schema ORDER BY c.conname"
            )
            actual_constraints = connection.execute(definitions, {"table": table.name, "schema": "public"}).all()
            expected_constraints = connection.execute(
                definitions, {"table": table.name, "schema": "t02_expected"}
            ).all()
            assert [(name, definition.replace("t02_expected.", "")) for name, definition in expected_constraints] == [
                (name, definition) for name, definition in actual_constraints
            ]
            assert {column["name"] for column in inspector.get_columns(table.name)} == set(table.columns.keys())
            retention_indexes = (
                {
                    BusinessEvent: {"e23_events_subject_idx", "e23_events_account_entity_idx"},
                    SelfReadinessEvidence: {"e23_self_readiness_owner_idx"},
                }.get(model, set())
                if include_chart_fact
                else set()
            )
            assert {
                (index["name"], tuple(index["column_names"]), index["unique"])
                for index in inspector.get_indexes(table.name)
                if not index.get("duplicates_constraint") and index["name"] not in retention_indexes
            } == {(index.name, tuple(column.name for column in index.columns), index.unique) for index in table.indexes}
            assert {item["name"] for item in inspector.get_check_constraints(table.name)} == {
                item.name
                for item in expected.tables[f"t02_expected.{table.name}"].constraints
                if isinstance(item, CheckConstraint)
            }
            assert {item["name"] for item in inspector.get_unique_constraints(table.name)} == {
                item.name for item in table.constraints if item.__class__.__name__ == "UniqueConstraint"
            }
        expected.drop_all(connection)
        connection.execute(text("DROP SCHEMA t02_expected"))

    async with session_factory() as session:
        await (await session.connection()).run_sync(parity)
        await session.execute(text("CREATE TABLE t02_migration_sentinel (id integer PRIMARY KEY)"))
        await session.execute(text("INSERT INTO t02_migration_sentinel VALUES (42)"))
        await session.commit()
    code, output = await migration("downgrade", "a8b9c0d1e2f3")
    assert code == 0, output
    async with session_factory() as session:
        assert await session.scalar(text("SELECT id FROM t02_migration_sentinel")) == 42
        assert await session.scalar(text("SELECT to_regclass('business_events')")) is None
    code, output = await migration("upgrade", "e23s08b001")
    assert code == 0, output
    async with session_factory.begin() as session:
        legacy = await emit_business_event(
            session,
            BusinessEventInput(
                event_type=EventType.BASIC_REPORT_READY,
                entity_id=UUID(int=49),
                subject_id=UUID(int=50),
                product=Product.SELF,
                occurred_at=NOW,
            ),
            recorded_at=NOW,
        )
    code, output = await migration("upgrade", "e23d7b001")
    assert code == 0, output
    async with session_factory.begin() as session:
        await (await session.connection()).run_sync(parity)
        assert await session.scalar(select(func.count()).select_from(SelfReadinessEvidence)) == 0
        assert legacy is not None
        stored_legacy = await session.get(BusinessEvent, legacy.id)
        assert stored_legacy is not None and stored_legacy.event_type == "basic_report_ready"
        assert (stored_legacy.entity_id, stored_legacy.subject_id, stored_legacy.product) == (
            UUID(int=49),
            UUID(int=50),
            "self",
        )
        assert stored_legacy.occurred_at == stored_legacy.created_at == NOW
        assert await session.scalar(select(BusinessEventOutbox.event_id)) == legacy.id
    for sql in (
        "UPDATE business_events SET mode = 'test'",
        "DELETE FROM business_events",
        "TRUNCATE business_events CASCADE",
    ):
        async with session_factory() as session:
            with pytest.raises(DBAPIError, match="business events are append-only"):
                await session.execute(text(sql))
    code, output = await migration("downgrade", "a8b9c0d1e2f3")
    assert code != 0
    assert "nonempty business monitoring history" in output
    async with session_factory() as session:
        assert await session.scalar(select(func.count()).select_from(BusinessEvent)) == 1
        assert await session.scalar(select(func.count()).select_from(BusinessEventOutbox)) == 1
        assert await session.scalar(text("SELECT id FROM t02_migration_sentinel")) == 42

    # Keep the parity checks at the historical D7 revision, but run the current
    # overview on the current schema, which includes the expiry boundary view.
    code, output = await migration("upgrade", "e23ret001")
    assert code == 0, output
    await _assert_migrated_d7_history(session_factory, monkeypatch)
    code, output = await migration("downgrade", "e23d7b001")
    assert code == 0, output
    code, output = await migration("downgrade", "e23s08b001")
    assert code != 0
    assert "keep retained Self readiness evidence" in output
    async with session_factory() as session:
        assert await session.scalar(text("SELECT version_num FROM alembic_version")) == "e23d7b001"
        assert await session.scalar(select(func.count()).select_from(SelfReadinessEvidence)) == 1
    code, output = await migration("upgrade", "e23ret001")
    assert code == 0, output
    await _assert_migrated_chart_creation(session_factory, legacy.id, parity)


async def _assert_migrated_chart_creation(
    sessions: async_sessionmaker[AsyncSession], legacy_id: UUID, parity: Callable[..., None]
) -> None:
    async with sessions() as db:
        existing_events = set((await db.scalars(select(BusinessEvent.id))).all())
        existing_outbox = set((await db.scalars(select(BusinessEventOutbox.event_id))).all())
        assert legacy_id in existing_events and legacy_id in existing_outbox
    for action, target in (("upgrade", "e23s11a001"), ("downgrade", "e23ret001"), ("upgrade", "e23s11a001")):
        code, output = await migration(action, target)
        assert code == 0, output
        async with sessions() as db:
            assert set((await db.scalars(select(BusinessEvent.id))).all()) == existing_events
            assert set((await db.scalars(select(BusinessEventOutbox.event_id))).all()) == existing_outbox

    async with sessions.begin() as db:
        await (await db.connection()).run_sync(parity, include_chart_fact=True)
        owner = UUID(int=60)
        expiry_owner = UUID(int=63)
        db.add_all(
            User(id=uid, email=f"chart-retention-{uid.int}@example.invalid", hashed_password=NO_LOGIN_HASH)
            for uid in (owner, expiry_owner)
        )
        await db.flush()
        chart = BusinessEventInput(
            event_type=EventType.NATAL_CHART_CREATED,
            entity_id=UUID(int=61),
            subject_id=owner,
            product=Product.SELF,
            occurred_at=datetime.now(UTC),
        )
        receipt = await emit_business_event(db, chart)
        assert receipt is not None
        expired = await emit_business_event(
            db,
            chart.model_copy(
                update={
                    "entity_id": UUID(int=62),
                    "subject_id": expiry_owner,
                    "occurred_at": NOW,
                }
            ),
        )
        assert expired is not None

    invalid_chart_id = UUID(int=64)
    canonical_key = f"v1:natal_chart_created:{invalid_chart_id}:-"
    for subject, product, details, key in (
        (None, "self", "{}", canonical_key),
        (owner, None, "{}", canonical_key),
        (owner, "self", '{"private":true}', canonical_key),
        (owner, "self", "{}", "wrong-key"),
    ):
        async with sessions() as db:
            with pytest.raises(IntegrityError, match="ck_business_events_natal_chart_created"):
                await db.execute(
                    text("""
                        INSERT INTO business_events (id, schema_version, event_type, semantic_key, entity_id,
                                                     subject_id, occurred_at, mode, product, details)
                        SELECT :id, 1, event_type, :key, :id, :subject, occurred_at, mode, :product,
                               CAST(:details AS jsonb)
                          FROM business_events WHERE id = :source
                    """),
                    {
                        "id": invalid_chart_id,
                        "source": receipt.id,
                        "subject": subject,
                        "product": product,
                        "details": details,
                        "key": key,
                    },
                )

    code, output = await migration("downgrade", "e23ret001")
    assert code != 0 and "keep retained natal-chart creation facts" in output
    async with sessions.begin() as db:
        assert await db.scalar(text("SELECT version_num FROM alembic_version")) == "e23s11a001"
        assert await db.get(BusinessEvent, receipt.id) is not None
        await db.execute(text("SELECT public.e23_erase_analytics(:owner)"), {"owner": owner})
    async with sessions.begin() as db:
        assert await emit_business_event(db, chart) is None  # restore/replay fence uses subject_id
        await db.execute(text("SELECT public.e23_expire_analytics()"))
    async with sessions() as db:
        for event_id in (receipt.id, expired.id):
            assert await db.get(BusinessEvent, event_id) is None
            assert (
                await db.scalar(select(BusinessEventOutbox.id).where(BusinessEventOutbox.event_id == event_id)) is None
            )


async def _assert_migrated_d7_history(
    sessions: async_sessionmaker[AsyncSession], monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_ENABLED", False)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mock")
    user_id, profile_id, generation_id = UUID(int=51), UUID(int=52), UUID(int=53)
    signup = datetime.now(UTC) - timedelta(days=1)
    async with sessions.begin() as db:
        await seed_self_owner(db, user_id, profile_id)
        await emit_business_event(
            db,
            BusinessEventInput(event_type=EventType.REGISTRATION_COMPLETED, entity_id=user_id, occurred_at=signup),
        )
        event_id, ready = await stage_historical_foundation(db, user_id, profile_id, generation_id)
    report_id = ready.entity_id
    assert await observe_self_readiness(sessions, event_id=event_id) == 1
    async with sessions() as db:
        proof = (await db.scalars(select(SelfReadinessEvidence))).one()
        assert proof.observed_at is not None and proof.report_id == report_id
        assert proof.generation_id == generation_id and proof.owner_id == user_id
    assert await observe_self_readiness(sessions, event_id=proof.event_id) == 0

    async def assert_historical_overview() -> None:
        async with sessions.begin() as db:
            await db.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
            overview = await build_overview(
                db,
                as_of=signup + timedelta(days=7),
                from_date=signup.date(),
                to_date=signup.date() + timedelta(days=1),
                timezone="UTC",
                enabled=True,
                coverage_since=datetime.combine(signup.date(), time.min, tzinfo=UTC),
            )
        d7 = overview.activation_d7
        assert (d7.status, d7.mature_count, d7.activated_count, d7.rate) == ("available", 1, 1, Decimal(1))

    await assert_historical_overview()
    for sql in (
        "UPDATE business_self_readiness_evidence SET event_id = (SELECT id FROM business_events WHERE entity_id = "
        "'00000000-0000-0000-0000-000000000031')",
        "UPDATE business_self_readiness_evidence SET generation_id = '00000000-0000-0000-0000-000000000001'",
        "UPDATE business_self_readiness_evidence SET owner_id = '00000000-0000-0000-0000-000000000001'",
        "UPDATE business_self_readiness_evidence SET report_id = '00000000-0000-0000-0000-000000000001'",
        "UPDATE business_self_readiness_evidence SET publish_not_before = publish_not_before - interval '1 second'",
        "UPDATE business_self_readiness_evidence SET observed_at = observed_at + interval '1 second'",
        "UPDATE business_self_readiness_evidence SET observed_at = NULL",
        "DELETE FROM business_self_readiness_evidence",
        "TRUNCATE business_self_readiness_evidence",
    ):
        async with sessions() as db:
            with pytest.raises(DBAPIError, match="Self readiness evidence is write-once"):
                await db.execute(text(sql))

    async with sessions.begin() as db:
        await db.execute(text("DELETE FROM astrotype_v2_natal_reports WHERE id = :id"), {"id": report_id})
    async with sessions() as db:
        assert await db.get(self_models.NatalReport, report_id) is None
    await assert_historical_overview()
