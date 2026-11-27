"""Exercise the E23 retention entrypoints on an explicitly disposable migrated database."""

import hashlib
import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from alembic.config import Config
from alembic.migration import MigrationContext
from alembic.operations import Operations
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.engine import Connection, make_url
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession, create_async_engine
from sqlalchemy.pool import NullPool

from app.modules.analytics.operations import project_business_events
from app.modules.analytics.schemas import BusinessEventInput, EventType
from app.modules.analytics.service import claim_outbox, complete_outbox, emit_business_event
from app.modules.analytics.usage_backfill import (
    CACHE,
    COUNTERS,
    MAX_ROWS,
    TOKENS,
    VERSION,
    _canonical,
    backfill_child_usage,
)
from tests.integration.test_child_generation_lifecycle import _seed_claimable_full_pipeline


@pytest.fixture
async def retention_db() -> AsyncIterator[AsyncEngine]:
    url = os.getenv("TEST_E23_RETENTION_DATABASE_URL")
    if not url:
        pytest.skip("explicit disposable E23 retention database required")
    dsn = make_url(url)
    socket_dir = dsn.query.get("host")
    assert dsn.drivername == "postgresql+asyncpg" and dsn.host is None
    assert isinstance(socket_dir, str) and socket_dir.startswith("/")
    assert dsn.username in {"e23_retention", "e23_ci"} and dsn.database == "e23_retention_tests"
    engine = create_async_engine(url, poolclass=NullPool)
    try:
        async with engine.connect() as db:
            assert await db.scalar(text("SELECT current_database()")) == "e23_retention_tests"
            assert await db.scalar(text("SELECT current_schemas(false)")) == ["public"]
            assert await db.scalar(text("SELECT inet_server_addr() IS NULL")) is True
            assert await db.scalar(text("SELECT version_num FROM alembic_version")) == "e23ret001"
        yield engine
    finally:
        await engine.dispose()


async def _event(
    db: AsyncConnection, owner: UUID, age: str, *, kind: str = "registration_completed", subject: bool = True
) -> UUID:
    event_id = uuid4()
    await db.execute(
        text("""
            INSERT INTO business_events
                (id, schema_version, event_type, semantic_key, entity_id, subject_id, occurred_at, mode, details)
            VALUES (:id, 1, :kind, :key, :owner, :subject,
                    now() - CAST(CAST(:age AS text) AS interval), 'unknown', '{}')
        """),
        {
            "id": event_id,
            "kind": kind,
            "key": str(event_id),
            "owner": owner,
            "age": age,
            "subject": owner if subject else None,
        },
    )
    return event_id


async def _owner(db: AsyncConnection) -> UUID:
    owner = uuid4()
    await db.execute(
        text("INSERT INTO users(id,email,hashed_password,is_active,is_superuser) VALUES (:id,:email,'!',true,false)"),
        {"id": owner, "email": f"{owner}@example.invalid"},
    )
    return owner


async def test_expiry_uses_a_fixed_cutoff_and_returns_only_counts(retention_db: AsyncEngine) -> None:
    async with retention_db.connect() as db:
        owner = await _owner(db)
        stale = await _event(db, owner, "90 days 1 minute")
        fresh = await _event(db, owner, "89 days 23 hours 59 minutes")
        for age, event in (("91 days", stale), ("89 days", fresh)):
            await _outbox(db, event)
            await _transport(db, age)
        result = await db.scalar(text("SELECT public.e23_expire_analytics()"))
        assert result["business_events"] == 1
        assert result["business_event_outbox"] == 1
        assert result["business_transport_usage"] == 1
        assert all(type(value) is int and value >= 0 for value in result.values())
        assert (await db.execute(text("SELECT id FROM business_events"))).scalars().all() == [fresh]
        assert stale != fresh
        assert not any((await db.scalar(text("SELECT public.e23_expire_analytics()"))).values())


async def test_erasure_permissions_are_only_for_fixed_entrypoints(retention_db: AsyncEngine) -> None:
    async with retention_db.connect() as db:
        owner = await _owner(db)
        await _event(db, owner, "1 day")
        await db.execute(text("CREATE ROLE e23_retention_app_probe NOLOGIN"))
        await db.execute(text("CREATE ROLE e23_retention_operator_probe NOLOGIN"))
        await db.execute(text("GRANT SELECT, DELETE ON business_events TO e23_retention_app_probe"))
        await db.execute(
            text("GRANT EXECUTE ON FUNCTION public.e23_erase_analytics(uuid) TO e23_retention_operator_probe")
        )
        await db.execute(text("SET LOCAL e23.retention = 'on'"))
        for role, statements in (
            (
                "e23_retention_app_probe",
                (
                    ("SELECT public.e23_erase_analytics(:owner)", "42501"),
                    ("SELECT public.e23_expire_analytics()", "42501"),
                    ("DELETE FROM business_events", "55000"),
                    ("SELECT public.e23_remove_analytics(:owner, false)", "42501"),
                    ("SELECT * FROM public.e23_retention_gate", "42501"),
                    ("UPDATE public.e23_retention_gate SET deleting = true", "42501"),
                    ("UPDATE public.e23_retention_coverage SET expired_through = NULL", "55000"),
                ),
            ),
            (
                "e23_retention_operator_probe",
                (
                    ("SELECT public.e23_expire_analytics()", "42501"),
                    ("SELECT * FROM business_events", "42501"),
                    ("DELETE FROM business_events", "42501"),
                ),
            ),
        ):
            await db.execute(text(f"SET LOCAL ROLE {role}"))
            result_cutoff = await db.execute(text("SELECT expired_through FROM public.e23_retention_coverage"))
            assert result_cutoff.scalar_one() is None
            assert not await db.scalar(text("SELECT has_table_privilege('public.e23_retention_coverage', 'UPDATE')"))
            for sql, code in statements:
                with pytest.raises(DBAPIError) as refused:
                    async with db.begin_nested():
                        await db.execute(text(sql), {"owner": owner})
                assert getattr(refused.value.orig, "sqlstate", None) == code, sql
            await db.execute(text("RESET ROLE"))
        await db.execute(text("SET LOCAL ROLE e23_retention_operator_probe"))
        result = await db.scalar(text("SELECT public.e23_erase_analytics(:owner)"), {"owner": owner})
        assert result["business_events"] == 1
        assert all(type(value) is int and value >= 0 for value in result.values())
        await db.execute(text("RESET ROLE"))
        assert await db.scalar(text("SELECT count(*) FROM users WHERE id = :owner"), {"owner": owner}) == 1
        await db.execute(
            text("GRANT EXECUTE ON FUNCTION public.e23_expire_analytics() TO e23_retention_operator_probe")
        )
        await db.execute(text("SET LOCAL ROLE e23_retention_operator_probe"))
        assert not any((await db.scalar(text("SELECT public.e23_expire_analytics()"))).values())


async def _transport(db: AsyncConnection, age: str) -> None:
    await db.execute(
        text("""
        INSERT INTO business_transport_usage(attempt_id, occurred_at, provider, model_ref, outcome)
        VALUES (gen_random_uuid(), now() - CAST(CAST(:age AS text) AS interval),
                'deepseek', 'model-sha256:' || repeat('a',64), 'succeeded')
    """),
        {"age": age},
    )


async def _outbox(db: AsyncConnection, event: UUID, *, due: bool = True) -> None:
    await db.execute(
        text("""
        INSERT INTO business_event_outbox(id, event_id, destination, status, attempts, next_attempt_at, delivered_at)
        VALUES (gen_random_uuid(), :event, 'internal_projection', 'pending', 0,
                CASE WHEN :due THEN now() ELSE now() + interval '1 day' END, NULL)
    """),
        {"event": event, "due": due},
    )


async def _refused(db: AsyncConnection, sql: str, code: str, values: dict[str, UUID] | None = None) -> None:
    with pytest.raises(DBAPIError) as refused:
        async with db.begin_nested():
            await db.execute(text(sql), values or {})
    assert getattr(refused.value.orig, "sqlstate", None) == code


async def test_lease_completion_does_not_remove_a_bystanders_daily_count(retention_db: AsyncEngine) -> None:
    async with retention_db.connect() as db:
        owner, bystander = await _owner(db), await _owner(db)
        completed = await _event(db, owner, "1 day")
        await _outbox(db, completed)
        now = datetime.now(UTC)
        async with AsyncSession(bind=db, join_transaction_mode="create_savepoint") as session, session.begin():
            claim = await claim_outbox(session, now=now, lease_seconds=30)
            assert claim is not None and claim.event_id == completed
            assert await complete_outbox(session, claim, now=now)
        assert await db.scalar(text("SELECT status FROM business_event_outbox")) == "delivered"
        projected = await _event(db, bystander, "1 day")
        await _outbox(db, projected)
        async with AsyncSession(bind=db, join_transaction_mode="create_savepoint") as session, session.begin():
            assert await project_business_events(session) == 1
        assert await db.scalar(text("SELECT event_count FROM business_daily_counts")) == 1
        assert await db.scalar(text("SELECT event_id FROM business_daily_count_contributions")) == projected
        with pytest.raises(DBAPIError, match="E23 daily contribution provenance exists"):
            async with db.begin_nested():
                await db.run_sync(_revision, "downgrade")

        erase = text("SELECT public.e23_erase_analytics(:owner)")
        result = await db.scalar(erase, {"owner": owner})
        assert result["business_events"] == result["business_event_outbox"] == 1
        assert result["business_daily_counts"] == 0
        assert await db.scalar(text("SELECT event_count FROM business_daily_counts")) == 1
        assert (await db.scalar(erase, {"owner": bystander}))["business_daily_counts"] == 1
        assert await db.scalar(text("SELECT count(*) FROM business_daily_counts")) == 0
        assert await db.scalar(text("SELECT count(*) FROM business_daily_count_contributions")) == 0


async def test_account_erasure_preserves_authority_and_other_daily_contributions(retention_db: AsyncEngine) -> None:
    async with retention_db.connect() as db:
        owner, bystander = await _owner(db), await _owner(db)
        owner_reg = await _event(db, owner, "1 day", subject=False)
        other_reg = await _event(db, bystander, "1 day", subject=False)
        await _outbox(db, owner_reg)
        await _outbox(db, other_reg)
        await _outbox(db, await _event(db, owner, "1 day", subject=False), due=False)
        async with AsyncSession(bind=db, join_transaction_mode="create_savepoint") as session, session.begin():
            assert await project_business_events(session) == 2
        assert await db.scalar(text("SELECT event_count FROM business_daily_counts")) == 2
        readiness = await _event(db, owner, "1 day", kind="basic_report_ready")
        purchase = await _event(db, owner, "1 day", kind="payment_confirmed")
        await db.execute(
            text("""
            INSERT INTO business_self_readiness_evidence(event_id,report_id,owner_id,generation_id,publish_not_before)
            VALUES (:readiness, gen_random_uuid(), :owner, gen_random_uuid(), now())
        """),
            {"readiness": readiness, "owner": owner},
        )
        await db.execute(
            text("""
            INSERT INTO analytics_yandex_conversion_exports(event_id,status,counter_id,target,policy_version)
            VALUES (:purchase, 'outcome_unknown', 42, 'test', 'test')
        """),
            {"purchase": purchase},
        )
        attribution = """
            INSERT INTO analytics_attributions(owner_id,revoked_at,expires_at)
            VALUES (:owner,now(),now() + interval '1 day')
        """
        await db.execute(text(attribution), {"owner": owner})
        await db.execute(
            text("""
            INSERT INTO payments(id,user_id,amount,provider) VALUES (gen_random_uuid(), :owner, 1, 'test')
        """),
            {"owner": owner},
        )
        await _transport(db, "1 day")

        erase = text("SELECT public.e23_erase_analytics(:owner)")
        assert await db.scalar(erase, {"owner": owner}) == {
            "business_events": 4,
            "business_event_outbox": 2,
            "business_self_readiness_evidence": 1,
            "analytics_yandex_conversion_exports": 1,
            "analytics_attributions": 1,
            "business_daily_counts": 1,
            "business_child_usage_projection": 0,
            "business_transport_usage": 0,
        }
        assert not any((await db.scalar(erase, {"owner": owner})).values())
        assert (await db.execute(text("SELECT id FROM business_events"))).scalars().all() == [other_reg]
        assert await db.scalar(text("SELECT event_count FROM business_daily_counts")) == 1
        assert await db.scalar(text("SELECT count(*) FROM business_transport_usage")) == 1
        assert await db.scalar(text("SELECT count(*) FROM payments WHERE user_id = :owner"), {"owner": owner}) == 1
        assert await db.scalar(text("SELECT count(*) FROM users WHERE id = :owner"), {"owner": owner}) == 1
        await _refused(db, attribution, "P2301", {"owner": owner})
        await _refused(db, attribution, "55000", {"owner": uuid4()})
        await _refused(db, "DELETE FROM business_events", "55000")
        await _refused(db, "TRUNCATE business_events CASCADE", "55000")
        await _refused(db, "UPDATE business_transport_usage SET provider = 'openrouter'", "23514")
        assert (await db.scalar(erase, {"owner": bystander}))["business_daily_counts"] == 1
        assert await db.scalar(text("SELECT count(*) FROM business_daily_counts")) == 0


def _revision(db: Connection, direction: str) -> None:
    config = Config("alembic.ini")
    config.set_main_option("path_separator", "os")
    revision = ScriptDirectory.from_config(config).get_revision("e23ret001")
    assert revision is not None
    with Operations.context(MigrationContext.configure(db)):
        getattr(revision.module, direction)()


async def test_upgrade_does_not_infer_legacy_contributions_from_a_shared_bucket(retention_db: AsyncEngine) -> None:
    async with retention_db.connect() as db:
        await db.run_sync(_revision, "downgrade")
        owner, bystander = await _owner(db), await _owner(db)
        for account in (owner, bystander):
            event = await _event(db, account, "1 day")
            await _outbox(db, event)
            now = datetime.now(UTC)
            async with AsyncSession(bind=db, join_transaction_mode="create_savepoint") as session, session.begin():
                claim = await claim_outbox(session, now=now, lease_seconds=30)
                assert claim is not None and claim.event_id == event
                assert await complete_outbox(session, claim, now=now)
        # Exactly one legacy contribution, but the shared aggregate and delivery
        # rows cannot establish which event created it.
        await db.execute(
            text("""
            INSERT INTO business_daily_counts(business_date,event_type,mode,product,event_count)
            SELECT timezone('Europe/Moscow',occurred_at)::date,event_type,mode,'',1
            FROM business_events WHERE subject_id = :owner
        """),
            {"owner": bystander},
        )
        await db.run_sync(_revision, "upgrade")
        await db.run_sync(_revision, "downgrade")
        await db.run_sync(_revision, "upgrade")
        assert await db.scalar(text("SELECT event_count FROM business_daily_counts")) == 1
        erased = await db.scalar(text("SELECT public.e23_erase_analytics(:owner)"), {"owner": owner})
        assert erased["business_events"] == 1
        assert erased["business_daily_counts"] == 0
        assert await db.scalar(text("SELECT event_count FROM business_daily_counts")) == 1


async def _child_source(db: AsyncConnection, age_days: int) -> tuple[UUID, UUID, datetime]:
    segment = uuid4()
    created = datetime.now(UTC) - timedelta(days=age_days)
    async with AsyncSession(bind=db, expire_on_commit=False, join_transaction_mode="create_savepoint") as session:
        seed, generation = await _seed_claimable_full_pipeline(session, idempotency_key=str(segment))
    await db.execute(
        text("""
        INSERT INTO child_segment_generations
            (id,child_profile_id,generation_id,created_at,section_key,status,model,prompt_version,evidence_refs,diagnostics)
        VALUES (:segment,:child,:generation,:created,'fixture','ready','model-sha256:' || repeat('a',64),
                'fixture','[]','{"provider":"deepseek"}')
    """),
        {"segment": segment, "child": seed.child_id, "generation": generation.generation_id, "created": created},
    )
    return seed.owner_id, segment, created


async def _child_project(db: AsyncConnection, segment: UUID, created: datetime) -> None:
    await db.execute(
        text("""
        INSERT INTO business_child_usage_projection(segment_id,segment_created_at,section_outcome,provider,model_ref)
        VALUES (:segment, :created, 'ready', 'deepseek', 'model-sha256:' || repeat('a',64))
    """),
        {"segment": segment, "created": created},
    )


async def _apply_child_backfill(db: AsyncConnection, created: datetime) -> int:
    start, end = created - timedelta(minutes=1), created + timedelta(minutes=1)
    # Only the real apply path is used inside this transaction; dry-run explicitly
    # requires setting an independent read-only transaction before any statements.
    rows = (
        await db.execute(
            text("""
        SELECT id AS segment_id, created_at AS segment_created_at, status AS section_outcome,
               'deepseek' AS provider, model AS model_ref
        FROM child_segment_generations WHERE created_at >= :start AND created_at < :end ORDER BY created_at, id
    """),
            {"start": start, "end": end},
        )
    ).mappings()
    shaped = [dict(row) | dict.fromkeys((*COUNTERS, *TOKENS, *CACHE)) for row in rows]
    database = "e23_retention_tests"
    digest = hashlib.sha256(_canonical([VERSION, database, start, end, MAX_ROWS, 0, shaped]).encode()).hexdigest()
    result = await backfill_child_usage(db, start=start, end=end, expected_database=database, apply_digest=digest)
    return result.inserted


async def test_child_legacy_lineage_and_expired_backfill_refusal(retention_db: AsyncEngine) -> None:
    async with retention_db.connect() as db:
        await db.run_sync(_revision, "downgrade")
        owner, segment, created = await _child_source(db, 1)
        await _child_project(db, segment, created)
        fresh_orphan = uuid4()
        await _child_project(db, fresh_orphan, created)  # legacy orphan: no safe owner lookup
        _, stale, stale_created = await _child_source(db, 91)
        await _child_project(db, stale, stale_created)
        await _child_project(db, uuid4(), stale_created)
        await db.run_sync(_revision, "upgrade")
        assert await db.scalar(text("SELECT count(*) FROM business_child_usage_projection")) == 4
        assert await db.scalar(text("SELECT count(*) FROM e23_child_usage_lineage")) == 2
        # Exercise the existing authoritative Child purger's mutation permission
        # in the fixture only; the retention entrypoint never sets it.
        await db.execute(text("SET LOCAL app.child_purge = 'on'"))
        await db.execute(text("DELETE FROM child_segment_generations WHERE id = :segment"), {"segment": segment})
        await db.execute(text("SET LOCAL app.child_purge = 'off'"))
        erase = text("SELECT public.e23_erase_analytics(:owner)")
        assert (await db.scalar(erase, {"owner": owner}))["business_child_usage_projection"] == 1
        assert not any((await db.scalar(erase, {"owner": owner})).values())
        assert (await db.scalar(text("SELECT public.e23_expire_analytics()")))["business_child_usage_projection"] == 2
        with pytest.raises(DBAPIError, match="expired Child usage cannot be projected"):
            async with db.begin_nested():
                await _apply_child_backfill(db, stale_created)
        next_owner, _, recent = await _child_source(db, 2)
        assert await _apply_child_backfill(db, recent) == 1
        assert (await db.scalar(text("SELECT public.e23_erase_analytics(:owner)"), {"owner": next_owner}))[
            "business_child_usage_projection"
        ] == 1
        with pytest.raises(DBAPIError, match="account analytics recording is not admissible"):
            async with db.begin_nested():
                await _apply_child_backfill(db, recent)
        assert (await db.execute(text("SELECT segment_id FROM business_child_usage_projection"))).scalars().all() == [
            fresh_orphan
        ]
        assert await db.scalar(text("SELECT count(*) FROM e23_child_usage_lineage")) == 0
        with pytest.raises(DBAPIError, match="E23 retention or erasure has run"):
            async with db.begin_nested():
                await db.run_sync(_revision, "downgrade")


async def test_entrypoint_fails_closed_when_restore_loses_the_public_revoke(retention_db: AsyncEngine) -> None:
    async with retention_db.connect() as db:
        await db.execute(text("GRANT EXECUTE ON FUNCTION public.e23_expire_analytics() TO PUBLIC"))
        await _refused(db, "SELECT public.e23_expire_analytics()", "42501")


@pytest.mark.parametrize("lock_sql", ["pg_advisory_xact_lock(2307, 1)", "pg_advisory_xact_lock(71002309::bigint)"])
async def test_retention_serializes_with_projector_and_backfill(retention_db: AsyncEngine, lock_sql: str) -> None:
    async with retention_db.connect() as existing_job, retention_db.connect() as maintenance:
        await existing_job.execute(text(f"SELECT {lock_sql}"))
        await maintenance.execute(text("SET LOCAL lock_timeout = '150ms'"))
        await _refused(maintenance, "SELECT public.e23_expire_analytics()", "55P03")
        await existing_job.rollback()
        assert not any((await maintenance.scalar(text("SELECT public.e23_expire_analytics()"))).values())


async def test_retention_failure_rolls_back_dependencies_and_releases_guard(retention_db: AsyncEngine) -> None:
    async with retention_db.connect() as db:
        owner = await _owner(db)
        event = await _event(db, owner, "100 days")
        await _outbox(db, event)
        async with AsyncSession(bind=db, join_transaction_mode="create_savepoint") as session, session.begin():
            assert await project_business_events(session) == 1
        await db.execute(
            text("""
            CREATE FUNCTION public.e23_test_reject_delete() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN RAISE EXCEPTION 'test-only deletion failure'; END $$
        """)
        )
        await db.execute(
            text("""
            CREATE TRIGGER z_e23_test_reject_delete BEFORE DELETE ON public.business_events
            FOR EACH STATEMENT EXECUTE FUNCTION public.e23_test_reject_delete()
        """)
        )
        await _refused(db, "SELECT public.e23_expire_analytics()", "P0001")
        assert await db.scalar(text("SELECT event_id FROM business_event_outbox")) == event
        assert await db.scalar(text("SELECT id FROM business_events")) == event
        assert await db.scalar(text("SELECT event_id FROM business_daily_count_contributions")) == event
        assert await db.scalar(text("SELECT event_count FROM business_daily_counts")) == 1
        assert await db.scalar(text("SELECT deleting OR used FROM public.e23_retention_gate")) is False
        result_cutoff = await db.execute(text("SELECT expired_through FROM public.e23_retention_coverage"))
        assert result_cutoff.scalar_one() is None
        await _refused(db, "DELETE FROM public.business_events", "55000")


async def test_existing_writes_are_ordered_before_erasure_and_replays_are_denied(retention_db: AsyncEngine) -> None:
    async with retention_db.connect() as writer, retention_db.connect() as maintenance:
        owner = await _owner(writer)
        event = await _event(writer, owner, "1 day")
        await maintenance.execute(text("SET LOCAL lock_timeout = '150ms'"))
        erase = "SELECT public.e23_erase_analytics(:owner)"
        await _refused(maintenance, erase, "55P03", {"owner": owner})
        await writer.commit()
        try:
            assert (await maintenance.scalar(text(erase), {"owner": owner}))["business_events"] == 1
            assert await writer.scalar(text("SELECT id FROM business_events WHERE id = :id"), {"id": event}) == event
            await writer.execute(text("SET LOCAL lock_timeout = '150ms'"))
            with pytest.raises(DBAPIError) as blocked:
                async with writer.begin_nested():
                    await _event(writer, owner, "1 day")
            assert getattr(blocked.value.orig, "sqlstate", None) == "55P03"
            await maintenance.commit()
            assert await writer.scalar(text("SELECT id FROM business_events WHERE id = :id"), {"id": event}) is None
            with pytest.raises(DBAPIError, match="account analytics recording is not admissible"):
                async with writer.begin_nested():
                    await _event(writer, owner, "1 day")
        finally:
            await writer.rollback()
            await maintenance.rollback()
            async with maintenance.begin():
                # Revert only this test's committed state on the disposable DB.
                await maintenance.execute(text(erase), {"owner": owner})
                await maintenance.execute(text("DELETE FROM public.users WHERE id = :owner"), {"owner": owner})
                await maintenance.execute(
                    text("""
                    DELETE FROM public.e23_erasure_fences WHERE owner_digest = sha256(uuid_send(:owner))
                """),
                    {"owner": owner},
                )
                await maintenance.execute(text("UPDATE public.e23_retention_gate SET used = false WHERE singleton"))


async def test_erased_owner_skips_recording_without_rolling_back_product_write(retention_db: AsyncEngine) -> None:
    async with retention_db.connect() as db:
        owner = await _owner(db)
        await db.execute(text("SELECT public.e23_erase_analytics(:owner)"), {"owner": owner})
        async with AsyncSession(bind=db, join_transaction_mode="create_savepoint") as session, session.begin():
            await session.execute(text("UPDATE public.users SET is_verified = true WHERE id = :id"), {"id": owner})
            receipt = await emit_business_event(
                session,
                BusinessEventInput(
                    event_type=EventType.ACCOUNT_VERIFIED, entity_id=owner, occurred_at=datetime.now(UTC)
                ),
            )
            assert receipt is None
        assert await db.scalar(text("SELECT is_verified FROM public.users WHERE id = :id"), {"id": owner}) is True
        assert await db.scalar(text("SELECT count(*) FROM public.business_events")) == 0
        assert await db.scalar(text("SELECT count(*) FROM public.business_event_outbox")) == 0
