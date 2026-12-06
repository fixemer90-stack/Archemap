from __future__ import annotations

import importlib.util
import inspect
from datetime import UTC, date, datetime
from pathlib import Path
from typing import cast
from unittest.mock import AsyncMock, MagicMock
from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import Table, UniqueConstraint

EXPECTED_TABLES = {
    "child_profiles",
    "child_chart_versions",
    "child_age_snapshots",
    "child_parent_style_scores",
    "child_need_scores",
    "child_synastry_evidence",
    "child_interaction_scores",
    "child_questionnaire_sessions",
    "child_answers",
    "child_context_resolutions",
    "child_guidance_facts",
    "child_segment_generations",
    "child_reports",
    "child_report_assemblies",
    "child_report_age_guidance",
    "child_generations",
    "child_generation_events",
    "child_generation_request_aliases",
}
ROOT = Path(__file__).resolve().parents[3]
MIGRATION = ROOT / "alembic" / "versions" / "a2b3c4d5e6f7_add_child_report_foundation.py"
AGE_SNAPSHOT_MIGRATION = ROOT / "alembic" / "versions" / "b3c4d5e6f7a8_include_age_snapshot_input_hash.py"
PARENT_STYLE_VERSION_MIGRATION = ROOT / "alembic" / "versions" / "c4d5e6f7a8b9_version_child_parent_style_profiles.py"
GENERATION_LIFECYCLE_MIGRATION = ROOT / "alembic" / "versions" / "a8b9c0d1e2f3_add_child_generation_lifecycle.py"


def test_child_domain_schemas_enforce_birth_time_score_and_lineage_contracts() -> None:
    from app.modules.child.schemas import (
        BirthTimeConfidence,
        ChildDimensionScoreCreate,
        ChildLifecycleStatus,
        ChildProfileCreate,
    )

    profile = ChildProfileCreate(
        display_name="Миша",
        relationship_type="son",
        child_gender="male",
        birth_date=date(2021, 5, 12),
        birth_time=None,
        birth_time_confidence=BirthTimeConfidence.UNKNOWN,
        birth_place="Москва",
        latitude=55.7558,
        longitude=37.6173,
        timezone="Europe/Moscow",
        caregiver_context={"primary_caregiver": True},
        idempotency_key="child-create-1",
    )
    assert profile.birth_time_confidence is BirthTimeConfidence.UNKNOWN
    assert profile.status is ChildLifecycleStatus.ACTIVE

    score = ChildDimensionScoreCreate(
        dimension="autonomy_balance",
        score=64,
        confidence=0.78,
        scoring_version="child-interaction-mvp-1",
        evidence_refs=["synastry:1", "parent-style:2"],
    )
    assert score.score == 64

    for field, value in (("score", 101), ("confidence", 1.01)):
        payload = score.model_dump()
        payload[field] = value
        with pytest.raises(ValidationError):
            ChildDimensionScoreCreate.model_validate(payload)

    with pytest.raises(ValidationError):
        ChildDimensionScoreCreate(
            dimension="autonomy_balance",
            score=50,
            confidence=0.5,
            scoring_version="child-interaction-mvp-1",
            evidence_refs=[],
        )


def test_orm_declares_isolated_child_entities_and_complete_lineage() -> None:
    from app.modules.child import models

    mapped = {
        value.__table__.name: value
        for value in vars(models).values()
        if isinstance(value, type) and hasattr(value, "__table__") and value.__table__.name.startswith("child_")
    }
    assert set(mapped) == EXPECTED_TABLES

    profile = cast(Table, models.ChildProfile.__table__)
    assert {
        "owner_user_id",
        "parent_profile_id",
        "display_name",
        "birth_date",
        "birth_time",
        "birth_time_confidence",
        "caregiver_context",
        "birth_data_hash",
        "idempotency_key",
        "status",
        "version",
    } <= set(profile.columns.keys())
    assert any(
        {column.name for column in constraint.columns} == {"owner_user_id", "idempotency_key"}
        for constraint in profile.constraints
        if isinstance(constraint, UniqueConstraint)
    )

    for table_name, model in mapped.items():
        if table_name not in {"child_profiles", "child_generation_events", "child_generation_request_aliases"}:
            assert "child_profile_id" in model.__table__.columns, table_name

    aliases = cast(Table, models.ChildGenerationRequestAlias.__table__)
    assert set(aliases.columns.keys()) == {"owner_user_id", "idempotency_key_hash", "generation_id"}
    assert set(aliases.primary_key.columns.keys()) == {"owner_user_id", "idempotency_key_hash"}
    (alias_lineage,) = aliases.foreign_key_constraints
    assert alias_lineage.ondelete == "CASCADE"
    assert {element.target_fullname for element in alias_lineage.elements} == {
        "child_generations.owner_user_id",
        "child_generations.generation_id",
    }

    event = cast(Table, models.ChildGenerationEvent.__table__)
    assert {
        "generation_id",
        "event_code",
        "status_from",
        "status_to",
        "attempt_number",
        "error_code",
        "task_correlation",
        "occurred_at",
    } <= set(event.columns.keys())
    assert {"payload", "message", "child_profile_id"}.isdisjoint(event.columns.keys())

    generation = cast(Table, models.ChildGeneration.__table__)
    assert {
        "owner_user_id",
        "child_profile_id",
        "parent_chart_id",
        "child_chart_version_id",
        "generation_id",
        "operation",
        "idempotency_key",
        "status",
        "operation_payload",
        "claim_token",
        "lease_expires_at",
        "dispatch_expires_at",
    } <= set(generation.columns.keys())
    assert any(
        {column.name for column in constraint.columns} == {"owner_user_id", "operation", "idempotency_key"}
        for constraint in generation.constraints
        if isinstance(constraint, UniqueConstraint)
    )

    report = cast(Table, models.ChildReport.__table__)
    assert {
        "generation_id",
        "parent_chart_id",
        "child_chart_version_id",
        "version",
        "status",
        "report_payload",
        "presentation_manifest",
    } <= set(report.columns.keys())
    assert any(
        {column.name for column in constraint.columns} == {"child_profile_id", "version"}
        for constraint in report.constraints
        if isinstance(constraint, UniqueConstraint)
    )

    age_guidance = cast(Table, models.ChildReportAgeGuidance.__table__)
    assert {"report_id", "age_snapshot_id", "version", "payload"} <= set(age_guidance.columns.keys())

    age_snapshot = cast(Table, models.ChildAgeSnapshot.__table__)
    assert any(
        {column.name for column in constraint.columns}
        == {"child_profile_id", "as_of_date", "age_rules_version", "input_hash"}
        for constraint in age_snapshot.constraints
        if isinstance(constraint, UniqueConstraint)
    )

    parent_style = cast(Table, models.ChildParentStyleScore.__table__)
    assert any(
        {column.name for column in constraint.columns} == {"generation_id", "dimension", "scoring_version"}
        for constraint in parent_style.constraints
        if isinstance(constraint, UniqueConstraint)
    )


def test_parent_style_version_migration_is_additive_and_has_fail_safe_downgrade() -> None:
    source = PARENT_STYLE_VERSION_MIGRATION.read_text(encoding="utf-8")
    upgrade = source.split("def upgrade()", 1)[1].split("def downgrade()", 1)[0]
    downgrade = source.split("def downgrade()", 1)[1]

    assert "uq_child_parent_style_generation_dimension_version" in source
    assert "uq_child_parent_style_generation_dimension" in source
    assert '"scoring_version"' in upgrade
    assert "drop_table" not in upgrade
    assert "GROUP BY generation_id, dimension" in downgrade
    assert "Refusing lossy downgrade" in downgrade
    assert downgrade.index("duplicate_groups") < downgrade.index("op.drop_constraint")


def test_child_foundation_migration_is_additive_reversible_and_legacy_safe() -> None:
    source = MIGRATION.read_text(encoding="utf-8")
    later_tables = {"child_report_assemblies", "child_generation_events", "child_generation_request_aliases"}
    for table in EXPECTED_TABLES - later_tables:
        assert table in source

    upgrade = source.split("def upgrade()", 1)[1].split("def downgrade()", 1)[0]
    assert "drop_table" not in upgrade
    for protected in (
        "users",
        "person_profiles",
        "reports",
        "payments",
        "entitlements",
        "astrotype_v2_natal_charts",
        "career_profiles",
    ):
        assert f'drop_table("{protected}")' not in source
        assert f'alter_column("{protected}"' not in source

    spec = importlib.util.spec_from_file_location("child_foundation_migration", MIGRATION)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    assert module.down_revision == "f1a2b3c4d5e6"


def test_generation_lifecycle_migration_owns_final_assembly_and_fencing_columns() -> None:
    source = GENERATION_LIFECYCLE_MIGRATION.read_text(encoding="utf-8")
    upgrade = source.split("def upgrade()", 1)[1].split("def downgrade()", 1)[0]

    assert "child_report_assemblies" in upgrade
    assert "lifecycle_token" in upgrade
    assert "operation_payload" in upgrade
    assert "dispatch_expires_at" in upgrade
    assert "child_generation_events" in upgrade
    assert "trg_child_report_assemblies_immutable" in upgrade
    assert "trg_child_generation_events_immutable" in upgrade
    assert "trg_child_segment_generations_immutable" in upgrade
    assert "guard_child_segment_generation_mutation" in upgrade
    assert "drop_table" not in upgrade
    downgrade = source.split("def downgrade()", 1)[1]
    assert "Refusing lossy downgrade" in downgrade
    assert downgrade.index("Refusing lossy downgrade") < downgrade.index("op.drop_index")


def test_age_snapshot_constraint_fix_is_additive_and_refuses_lossy_downgrade() -> None:
    source = AGE_SNAPSHOT_MIGRATION.read_text(encoding="utf-8")
    assert 'down_revision: str | None = "a2b3c4d5e6f7"' in source
    assert "uq_child_age_snapshots_profile_date_rules_input" in source
    assert '["child_profile_id", "as_of_date", "age_rules_version", "input_hash"]' in source
    upgrade = source.split("def upgrade()", 1)[1].split("def downgrade()", 1)[0]
    downgrade = source.split("def downgrade()", 1)[1]
    assert "delete" not in upgrade.lower()
    assert "update" not in upgrade.lower()
    assert "GROUP BY child_profile_id, as_of_date, age_rules_version" in downgrade
    assert "HAVING count(*) > 1" in downgrade
    assert "Refusing lossy downgrade" in downgrade
    assert downgrade.index("HAVING count(*) > 1") < downgrade.index("op.drop_constraint(_NEW_CONSTRAINT")


def test_age_snapshot_repository_clock_is_server_owned_with_explicit_test_injection() -> None:
    from app.modules.child.repository import ChildRepository, _server_now

    snapshot_parameters = inspect.signature(ChildRepository.create_age_snapshot_idempotently).parameters
    update_parameters = inspect.signature(ChildRepository.create_age_update_idempotently).parameters

    assert "as_of" not in snapshot_parameters
    assert "as_of" not in update_parameters
    assert snapshot_parameters["now"].default is None
    assert update_parameters["now"].default is None

    source = (ROOT / "app" / "modules" / "child" / "repository.py").read_text(encoding="utf-8")
    assert "datetime.now(UTC)" in source
    assert source.count("_lock_child_lineage(") >= 3

    injected = datetime(2026, 10, 16, 12, tzinfo=UTC)
    assert _server_now(injected) is injected
    with pytest.raises(ValueError, match="timezone-aware"):
        _server_now(datetime(2026, 10, 16, 12))
    with pytest.raises(ValueError, match="timezone-aware"):
        _server_now(date(2026, 10, 16))  # type: ignore[arg-type]


@pytest.mark.asyncio
async def test_repository_queries_are_owner_and_child_scoped() -> None:
    from app.modules.child.models import ChildProfile, ChildReport
    from app.modules.child.repository import ChildRepository

    owner_id = uuid4()
    child = ChildProfile(
        owner_user_id=owner_id,
        parent_profile_id=uuid4(),
        display_name="Миша",
        relationship_type="son",
        child_gender="male",
        birth_date=date(2021, 5, 12),
        birth_time=None,
        birth_time_confidence="unknown",
        birth_place="Москва",
        latitude=55.7558,
        longitude=37.6173,
        timezone="Europe/Moscow",
        caregiver_context={},
        birth_data_hash="a" * 64,
        idempotency_key="child-create-1",
        status="active",
        version=1,
    )
    report = ChildReport(
        child_profile_id=child.id,
        parent_chart_id=uuid4(),
        child_chart_version_id=uuid4(),
        generation_id=uuid4(),
        idempotency_key="report-create-1",
        version=2,
        status="deterministic_ready",
        scoring_version="child-scoring-1",
        reference_version="child-reference-1",
        questionnaire_version="child-questionnaire-1",
        prompt_version="child-prompt-1",
        report_payload={},
        presentation_manifest={},
    )
    session = MagicMock()
    session.execute = AsyncMock(
        side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=child)),
            MagicMock(scalars=MagicMock(return_value=MagicMock(all=MagicMock(return_value=[child])))),
            MagicMock(scalar_one_or_none=MagicMock(return_value=report)),
        ]
    )
    session.scalar = AsyncMock(return_value=report.id)
    repository = ChildRepository(session)

    assert await repository.get_child_for_owner(child_id=child.id, owner_user_id=owner_id) is child
    assert await repository.list_children_for_owner(owner_user_id=owner_id) == [child]
    assert await repository.get_latest_report(child_profile_id=child.id, owner_user_id=owner_id) is report
    assert await repository.get_owned_report_id(report_id=report.id, owner_user_id=owner_id) == report.id

    statements = "\n".join(str(call.args[0]) for call in session.execute.await_args_list)
    assert "child_profiles.owner_user_id" in statements
    assert "child_profiles.status !=" in statements
    assert "child_reports.version DESC" in statements
    scalar_statement = str(session.scalar.await_args.args[0])
    assert "JOIN child_profiles" in scalar_statement
    assert "child_profiles.owner_user_id" in scalar_statement


@pytest.mark.asyncio
async def test_repository_child_creation_is_idempotent_and_rejects_cross_target_reuse() -> None:
    from app.modules.child.models import ChildProfile
    from app.modules.child.repository import ChildIdempotencyTargetMismatchError, ChildRepository

    owner_id = uuid4()
    parent_profile_id = uuid4()
    existing = ChildProfile(
        owner_user_id=owner_id,
        parent_profile_id=parent_profile_id,
        display_name="Миша",
        relationship_type="son",
        child_gender="male",
        birth_date=date(2021, 5, 12),
        birth_time=None,
        birth_time_confidence="unknown",
        birth_place="Москва",
        latitude=55.7558,
        longitude=37.6173,
        timezone="Europe/Moscow",
        caregiver_context={},
        birth_data_hash="a" * 64,
        idempotency_key="child-create-1",
        status="active",
        version=1,
    )
    session = MagicMock()
    session.scalar = AsyncMock(return_value=parent_profile_id)
    session.execute = AsyncMock(
        side_effect=[
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=existing)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=None)),
            MagicMock(scalar_one_or_none=MagicMock(return_value=existing)),
        ]
    )
    repository = ChildRepository(session)

    replay = await repository.create_child_idempotently(
        owner_user_id=owner_id,
        parent_profile_id=parent_profile_id,
        display_name="Миша",
        relationship_type="son",
        child_gender="male",
        birth_date=date(2021, 5, 12),
        birth_time=None,
        birth_time_confidence="unknown",
        birth_place="Москва",
        latitude=55.7558,
        longitude=37.6173,
        timezone="Europe/Moscow",
        caregiver_context={},
        birth_data_hash="a" * 64,
        idempotency_key="child-create-1",
    )
    assert replay.created is False
    assert replay.child is existing

    with pytest.raises(ChildIdempotencyTargetMismatchError):
        await repository.create_child_idempotently(
            owner_user_id=owner_id,
            parent_profile_id=parent_profile_id,
            display_name="Другой ребёнок",
            relationship_type="child",
            child_gender=None,
            birth_date=date(2020, 1, 1),
            birth_time=None,
            birth_time_confidence="unknown",
            birth_place="Казань",
            latitude=55.7963,
            longitude=49.1088,
            timezone="Europe/Moscow",
            caregiver_context={},
            birth_data_hash="b" * 64,
            idempotency_key="child-create-1",
        )

    source = (ROOT / "app" / "modules" / "child" / "repository.py").read_text(encoding="utf-8")
    assert "on_conflict_do_nothing" in source
    assert "uq_child_profiles_owner_idempotency" in source


def test_child_repository_imports_only_child_and_v2_storage_boundaries() -> None:
    source = (ROOT / "app" / "modules" / "child" / "repository.py").read_text(encoding="utf-8")

    assert "app.modules.child" in source
    assert "app.modules.career" not in source
    assert "app.modules.reports" not in source
    assert "ChartSnapshot" not in source
