"""Astrotype v2 bounded-context models."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Column,
    Connection,
    DateTime,
    Float,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Table,
    Text,
    UniqueConstraint,
    event,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from app.core.models import BaseModel
from app.modules.profiles import models as _profiles_models
from app.modules.users import models as _users_models  # noqa: F401 - register users metadata

# Keep metadata-created schemas consistent with the migration's initial mode.
self_generation_control = Table(
    "self_generation_control",
    BaseModel.metadata,
    Column("singleton", Boolean, primary_key=True),
    Column("mode", Text, nullable=False),
    Column("epoch", Integer, nullable=False),
    CheckConstraint("singleton AND epoch >= 0 AND mode IN ('legacy','draining','v3_only','paused')"),
)


@event.listens_for(self_generation_control, "after_create")
def _seed_control(table: Table, connection: Connection, **_: object) -> None:
    connection.execute(table.insert().values(singleton=True, mode="legacy", epoch=0))


class AspectDefinition(BaseModel):
    """Canonical definition of an astrological aspect used by v2."""

    __tablename__ = "astrotype_v2_aspect_definitions"
    __table_args__ = (UniqueConstraint("code", name="uq_astrotype_v2_aspect_definitions_code"),)

    code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    name: Mapped[str] = mapped_column(String(80), nullable=False)
    angle_degrees: Mapped[float] = mapped_column(Float, nullable=False)
    default_orb_degrees: Mapped[float] = mapped_column(Float, nullable=False)
    major: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    description: Mapped[str | None] = mapped_column(Text, nullable=True)


class AspectPairInterpretation(BaseModel):
    """Deterministic reference interpretation for a planet-pair aspect."""

    __tablename__ = "astrotype_v2_aspect_pair_interpretations"
    __table_args__ = (
        UniqueConstraint(
            "aspect_code",
            "planet_a",
            "planet_b",
            "locale",
            "source_version",
            name="uq_astrotype_v2_aspect_pair_interpretation",
        ),
    )

    aspect_code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    planet_a: Mapped[str] = mapped_column(String(40), nullable=False)
    planet_b: Mapped[str] = mapped_column(String(40), nullable=False)
    locale: Mapped[str] = mapped_column(String(10), nullable=False, default="ru")
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    keywords: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    source_version: Mapped[str] = mapped_column(String(40), nullable=False, default="v2.0")
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, index=True)


class NatalChart(BaseModel):
    """V2 normalized chart root keyed by existing platform user/profile."""

    __tablename__ = "astrotype_v2_natal_charts"
    __table_args__ = (
        UniqueConstraint(
            "profile_id",
            "engine_version",
            "input_hash",
            name="uq_astrotype_v2_natal_charts_profile_engine_input",
        ),
    )

    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("person_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    engine_version: Mapped[str] = mapped_column(String(40), nullable=False)
    input_hash: Mapped[str] = mapped_column(String(64), nullable=False, index=True)
    birth_datetime_utc: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    timezone: Mapped[str] = mapped_column(String(80), nullable=False)
    latitude: Mapped[float] = mapped_column(Float, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    house_system: Mapped[str] = mapped_column(String(10), nullable=False, default="P")
    calculation_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class NatalPlanetPosition(BaseModel):
    """One normalized planet/body position within a v2 natal chart."""

    __tablename__ = "astrotype_v2_natal_planet_positions"
    __table_args__ = (UniqueConstraint("chart_id", "body", name="uq_astrotype_v2_natal_planet_positions_chart_body"),)

    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    body: Mapped[str] = mapped_column(String(40), nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    latitude: Mapped[float | None] = mapped_column(Float, nullable=True)
    speed: Mapped[float | None] = mapped_column(Float, nullable=True)
    sign: Mapped[str] = mapped_column(String(20), nullable=False)
    sign_degree: Mapped[float] = mapped_column(Float, nullable=False)
    house_number: Mapped[int | None] = mapped_column(Integer, nullable=True)
    retrograde: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)


class NatalHouse(BaseModel):
    """One normalized house cusp within a v2 natal chart."""

    __tablename__ = "astrotype_v2_natal_houses"
    __table_args__ = (UniqueConstraint("chart_id", "house_number", name="uq_astrotype_v2_natal_houses_chart_house"),)

    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    house_number: Mapped[int] = mapped_column(Integer, nullable=False)
    longitude: Mapped[float] = mapped_column(Float, nullable=False)
    sign: Mapped[str] = mapped_column(String(20), nullable=False)


class NatalAspect(BaseModel):
    """One normalized aspect within a v2 natal chart."""

    __tablename__ = "astrotype_v2_natal_aspects"
    __table_args__ = (
        UniqueConstraint(
            "chart_id",
            "body_a",
            "body_b",
            "aspect_code",
            name="uq_astrotype_v2_natal_aspects_chart_pair_code",
        ),
    )

    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    body_a: Mapped[str] = mapped_column(String(40), nullable=False)
    body_b: Mapped[str] = mapped_column(String(40), nullable=False)
    aspect_code: Mapped[str] = mapped_column(String(40), nullable=False, index=True)
    angle_degrees: Mapped[float] = mapped_column(Float, nullable=False)
    orb_degrees: Mapped[float] = mapped_column(Float, nullable=False)
    applying: Mapped[bool | None] = mapped_column(Boolean, nullable=True)
    strength: Mapped[float | None] = mapped_column(Float, nullable=True)


class NatalChartBalance(BaseModel):
    """Aggregate deterministic balance metric for a v2 natal chart."""

    __tablename__ = "astrotype_v2_natal_chart_balances"
    __table_args__ = (
        UniqueConstraint("chart_id", "category", "key", name="uq_astrotype_v2_natal_chart_balances_chart_key"),
    )

    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    category: Mapped[str] = mapped_column(String(40), nullable=False)
    key: Mapped[str] = mapped_column(String(40), nullable=False)
    value: Mapped[float] = mapped_column(Float, nullable=False)
    rank: Mapped[int | None] = mapped_column(Integer, nullable=True)


class NatalChartPattern(BaseModel):
    """Detected deterministic natal chart pattern."""

    __tablename__ = "astrotype_v2_natal_chart_patterns"

    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    pattern_code: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    label: Mapped[str] = mapped_column(String(160), nullable=False)
    weight: Mapped[float | None] = mapped_column(Float, nullable=True)
    evidence: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class NatalFact(BaseModel):
    """One deterministic natal fact used by v2 synthesis/report generation."""

    __tablename__ = "astrotype_v2_natal_facts"
    __table_args__ = (
        UniqueConstraint(
            "chart_id",
            "fact_key",
            "source_version",
            name="uq_astrotype_v2_natal_facts_chart_key_version",
        ),
    )

    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    fact_type: Mapped[str] = mapped_column(String(60), nullable=False, index=True)
    fact_key: Mapped[str] = mapped_column(String(120), nullable=False, index=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    weight: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=1.0)
    polarity: Mapped[str | None] = mapped_column(String(40), nullable=True)
    section_hint: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    source_version: Mapped[str] = mapped_column(String(40), nullable=False, default="v2.0")


class NatalFactEvidence(BaseModel):
    """Source-row link explaining which deterministic chart entity supports a fact."""

    __tablename__ = "astrotype_v2_natal_fact_evidence"
    __table_args__ = (
        UniqueConstraint("fact_id", "source_table", "source_id", name="uq_astrotype_v2_natal_fact_evidence_source"),
    )

    fact_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_facts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    source_table: Mapped[str] = mapped_column(String(80), nullable=False)
    source_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True)
    source_key: Mapped[str | None] = mapped_column(String(160), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class NatalSynthesis(BaseModel):
    """Deterministic synthesis derived from v2 natal facts before LLM generation."""

    __tablename__ = "astrotype_v2_natal_syntheses"
    __table_args__ = (
        UniqueConstraint("chart_id", "source_version", name="uq_astrotype_v2_natal_syntheses_chart_version"),
    )

    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="ready", index=True)
    facts_version: Mapped[str] = mapped_column(String(40), nullable=False)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    source_version: Mapped[str] = mapped_column(String(40), nullable=False, default="v2.0")


class ReportOutline(BaseModel):
    """Deterministic outline and section plan for a v2 natal report."""

    __tablename__ = "astrotype_v2_report_outlines"
    __table_args__ = (
        UniqueConstraint("chart_id", "source_version", name="uq_astrotype_v2_report_outlines_chart_version"),
    )

    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="ready", index=True)
    outline: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    section_keys: Mapped[list[str]] = mapped_column(JSONB, nullable=False, default=list)
    source_version: Mapped[str] = mapped_column(String(40), nullable=False, default="v2.0")


class ReportSegmentGeneration(BaseModel):
    """LLM generation artifact for one report section/segment."""

    __tablename__ = "astrotype_v2_report_segment_generations"
    __table_args__ = (
        UniqueConstraint("outline_id", "section_key", name="uq_astrotype_v2_report_segments_outline_section"),
    )

    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    outline_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("astrotype_v2_report_outlines.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    section_key: Mapped[str] = mapped_column(String(80), nullable=False, index=True)
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="pending", index=True)
    provider: Mapped[str | None] = mapped_column(String(80), nullable=True)
    model: Mapped[str | None] = mapped_column(String(120), nullable=True)
    prompt_version: Mapped[str | None] = mapped_column(String(80), nullable=True)
    payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)


class NatalReportGeneration(BaseModel):
    """Durable status row for one v2 report generation request."""

    __tablename__ = "astrotype_v2_natal_report_generations"
    __table_args__ = (UniqueConstraint("generation_id", name="uq_astrotype_v2_report_generations_generation_id"),)

    generation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, index=True)
    celery_task_id: Mapped[str | None] = mapped_column(String(120), nullable=True, index=True)
    user_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True
    )
    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("person_profiles.id", ondelete="CASCADE"), nullable=False, index=True
    )
    report_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_reports.id", ondelete="SET NULL"), nullable=True, index=True
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="queued", index=True)
    diagnostics: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)


class NatalInfographicData(BaseModel):
    """Deterministic calculation-layer view-model data for the canonical v2 sample UI."""

    __tablename__ = "astrotype_v2_natal_infographic_data"
    __table_args__ = (
        UniqueConstraint("chart_id", "source_version", name="uq_astrotype_v2_natal_infographic_data_chart_version"),
    )

    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="ready", index=True)
    calculation_layer: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    source_version: Mapped[str] = mapped_column(String(40), nullable=False, default="v2.0")


class NatalReport(BaseModel):
    """Versioned v2 report artifact with deterministic and narrative payloads separated."""

    __tablename__ = "astrotype_v2_natal_reports"
    __table_args__ = (UniqueConstraint("chart_id", "version", name="uq_astrotype_v2_natal_reports_chart_version"),)

    chart_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_charts.id", ondelete="CASCADE"), nullable=False, index=True
    )
    synthesis_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("astrotype_v2_natal_syntheses.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    outline_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("astrotype_v2_report_outlines.id", ondelete="SET NULL"),
        nullable=True,
        index=True,
    )
    infographic_data_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("astrotype_v2_natal_infographic_data.id", ondelete="SET NULL"), nullable=True
    )
    status: Mapped[str] = mapped_column(String(40), nullable=False, default="deterministic_ready", index=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    generation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True), nullable=True, index=True)
    deterministic_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    narrative_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    assembled_payload: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False, default=dict)
    # Private candidate, never serialized by report readers until terminal publication succeeds.
    pending_publication: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True), nullable=True)


# The existing PK alone cannot target a composite ownership FK.
Index("uq_e29_profile_owner", _profiles_models.PersonProfile.id, _profiles_models.PersonProfile.user_id, unique=True)


class _SelfOwner:
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    profile_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))


class SelfSnapshotV3(_SelfOwner, BaseModel):
    """Private calculation input, including limitations. Never substitute a point chart."""

    __tablename__ = "self_v3_snapshots"
    __table_args__ = (
        ForeignKeyConstraint(
            ["profile_id", "user_id"], ["person_profiles.id", "person_profiles.user_id"], ondelete="CASCADE"
        ),
        UniqueConstraint("id", "profile_id", "user_id"),
        Index("ix_e29_snapshots_owner", "profile_id", "user_id"),
        CheckConstraint(
            "jsonb_typeof(chart)='object' AND jsonb_typeof(facts)='object' AND jsonb_typeof(limitations)='array'"
        ),
    )
    source_revision: Mapped[str] = mapped_column(String(128))
    engine_version: Mapped[str] = mapped_column(String(128))
    rules_version: Mapped[str] = mapped_column(String(128))
    chart: Mapped[dict[str, Any]] = mapped_column(JSONB)
    facts: Mapped[dict[str, Any]] = mapped_column(JSONB)
    limitations: Mapped[list[str]] = mapped_column(JSONB)


class SelfEditionV3(_SelfOwner, BaseModel):
    """Immutable V3 identity; candidates are never rows in the legacy report table."""

    __tablename__ = "self_v3_editions"
    __table_args__ = (
        ForeignKeyConstraint(
            ["snapshot_id", "profile_id", "user_id"],
            ["self_v3_snapshots.id", "self_v3_snapshots.profile_id", "self_v3_snapshots.user_id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("id", "profile_id", "user_id"),
        UniqueConstraint("profile_id", "version"),
        UniqueConstraint("profile_id", "request_id"),
        CheckConstraint("version > 0 AND narrative_version = 'self_v3'"),
        CheckConstraint("jsonb_typeof(plan)='array' AND jsonb_array_length(plan)>0"),
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    version: Mapped[int] = mapped_column(Integer)
    narrative_version: Mapped[str] = mapped_column(String(32))
    plan_version: Mapped[str] = mapped_column(String(128))
    plan: Mapped[list[str]] = mapped_column(JSONB)

    @classmethod
    def from_snapshot(
        cls,
        source: SelfSnapshotV3,
        *,
        user_id: uuid.UUID,
        profile_id: uuid.UUID,
        version: int,
        request_id: uuid.UUID,
        plan_version: str,
        plan: list[str],
    ) -> SelfEditionV3:
        if source.id is None or (user_id, profile_id) != (source.user_id, source.profile_id):
            raise ValueError("snapshot_owner_mismatch")
        if not plan_version.strip() or not plan or any(not k.strip() for k in plan) or len(set(plan)) != len(plan):
            raise ValueError("invalid_plan")
        return cls(
            id=uuid.uuid4(),
            snapshot_id=source.id,
            user_id=user_id,
            profile_id=profile_id,
            version=version,
            request_id=request_id,
            plan_version=plan_version,
            plan=list(plan),
            narrative_version="self_v3",
        )


class _SelfChild(_SelfOwner):
    edition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))


def _edition_fk() -> ForeignKeyConstraint:
    return ForeignKeyConstraint(
        ["edition_id", "profile_id", "user_id"],
        ["self_v3_editions.id", "self_v3_editions.profile_id", "self_v3_editions.user_id"],
        ondelete="CASCADE",
    )


class SelfQuotaDebitV3(BaseModel):
    """One charge per owner command. Profile removal must not replenish the allowance."""

    __tablename__ = "self_v3_quota_debits"
    __table_args__ = (UniqueConstraint("user_id", "request_id"), UniqueConstraint("edition_id", "user_id"))
    user_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"))
    request_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    edition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), unique=True)


class SelfEditV1(_SelfChild, BaseModel):
    """Private editorial checkpoint; never an eleventh chapter."""

    __tablename__ = "self_v3_edits"
    __table_args__ = (
        _edition_fk(),
        UniqueConstraint("edition_id"),
        CheckConstraint("status IN ('pending','sent','accepted','failed','unknown','rejected')"),
        CheckConstraint("(status='accepted') = (patch IS NOT NULL AND bodies IS NOT NULL)"),
    )
    snapshot_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True))
    digest: Mapped[str] = mapped_column(Text)
    version: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    intent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    patch: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    bodies: Mapped[dict[str, str] | None] = mapped_column(JSONB)
    reason: Mapped[str | None] = mapped_column(Text)


class SelfJobV3(_SelfChild, BaseModel):
    __tablename__ = "self_v3_jobs"
    __table_args__ = (
        _edition_fk(),
        UniqueConstraint("edition_id"),
        CheckConstraint(
            "(dispatch_token IS NULL) = (dispatch_until IS NULL) AND (dispatch_token IS NULL OR dispatched_at IS NULL)"
        ),
        Index("ix_self_v3_jobs_dispatch", "dispatched_at", "stop_reason", "updated_at", "id"),
        ForeignKeyConstraint(
            ["edition_id", "user_id"],
            ["self_v3_quota_debits.edition_id", "self_v3_quota_debits.user_id"],
            ondelete="CASCADE",
        ),
    )
    policy: Mapped[dict[str, Any]] = mapped_column(JSONB)
    deadline: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    stop_reason: Mapped[str | None] = mapped_column(Text)
    dispatch_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    dispatch_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    dispatched_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SelfAttemptV3(_SelfChild, BaseModel):
    __tablename__ = "self_v3_attempts"
    __table_args__ = (
        _edition_fk(),
        UniqueConstraint("edition_id", "stage", "chapter_key", "number", name="uq_e29_attempt_number"),
        UniqueConstraint(
            "id", "edition_id", "profile_id", "user_id", "stage", "chapter_key", "status", name="uq_e29_attempt_scope"
        ),
        CheckConstraint(
            "number>0 AND ((stage='chapter' AND btrim(chapter_key)<>'') OR (stage='synthesis' AND chapter_key=''))"
        ),
        CheckConstraint("status IN ('pending','running','succeeded','failed','unknown','cancelled')"),
    )
    stage: Mapped[str] = mapped_column(String(32))
    chapter_key: Mapped[str] = mapped_column(String(80))
    number: Mapped[int] = mapped_column(Integer)
    status: Mapped[str] = mapped_column(String(32))
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    intent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    error_code: Mapped[str | None] = mapped_column(String(80))
    usage: Mapped[dict[str, Any] | None] = mapped_column(JSONB(none_as_null=True))


class SelfChapterV3(_SelfChild, BaseModel):
    """One accepted body, tied to an actual successful attempt of this chapter."""

    __tablename__ = "self_v3_chapters"
    __table_args__ = (
        UniqueConstraint("edition_id", "chapter_key"),
        ForeignKeyConstraint(
            ["attempt_id", "edition_id", "profile_id", "user_id", "stage", "chapter_key", "attempt_status"],
            [
                f"self_v3_attempts.{k}"
                for k in ("id", "edition_id", "profile_id", "user_id", "stage", "chapter_key", "status")
            ],
            ondelete="CASCADE",
        ),
        CheckConstraint("stage='chapter' AND attempt_status='succeeded' AND btrim(body)<>''"),
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    stage: Mapped[str] = mapped_column(String(32))
    attempt_status: Mapped[str] = mapped_column(String(32), default="succeeded")
    chapter_key: Mapped[str] = mapped_column(String(80))
    body: Mapped[str] = mapped_column(Text)
    provenance: Mapped[dict[str, Any]] = mapped_column(JSONB)


class SelfPublicationV3(_SelfChild, BaseModel):
    """Only S09 can publish a completed edition. Never use creation time for visibility."""

    __tablename__ = "self_v3_publications"
    __table_args__ = (
        _edition_fk(),
        UniqueConstraint("edition_id"),
        UniqueConstraint("edition_id", "profile_id", "user_id"),
    )
    result: Mapped[dict[str, Any]] = mapped_column(JSONB)


class SelfActiveV3(_SelfChild, BaseModel):
    __tablename__ = "self_v3_active"
    __table_args__ = (
        UniqueConstraint("profile_id"),
        ForeignKeyConstraint(
            ["edition_id", "profile_id", "user_id"],
            ["self_v3_publications.edition_id", "self_v3_publications.profile_id", "self_v3_publications.user_id"],
            ondelete="CASCADE",
        ),
    )


class SelfSynthesisV3(_SelfChild, BaseModel):
    """One private synthesis and frozen outline per edition."""

    __tablename__ = "self_v3_syntheses"
    __table_args__ = (
        UniqueConstraint("edition_id"),
        ForeignKeyConstraint(
            ["attempt_id", "edition_id", "profile_id", "user_id", "stage", "chapter_key", "attempt_status"],
            [
                f"self_v3_attempts.{k}"
                for k in ("id", "edition_id", "profile_id", "user_id", "stage", "chapter_key", "status")
            ],
            ondelete="CASCADE",
        ),
        CheckConstraint("stage='synthesis' AND attempt_status='succeeded' AND chapter_key=''"),
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    stage: Mapped[str] = mapped_column(String(32))
    attempt_status: Mapped[str] = mapped_column(String(32), default="succeeded")
    chapter_key: Mapped[str] = mapped_column(String(80))
    scope: Mapped[str] = mapped_column(String(16))
    synthesis: Mapped[dict[str, Any]] = mapped_column(JSONB)
    outline: Mapped[dict[str, Any]] = mapped_column(JSONB)
    references_map: Mapped[dict[str, str]] = mapped_column(JSONB)


class SelfResearchV1(_SelfChild, BaseModel):
    """Private checkpoint before the separate planning request."""

    __tablename__ = "self_v3_research"
    __table_args__ = (
        UniqueConstraint("edition_id"),
        ForeignKeyConstraint(
            ["attempt_id", "edition_id", "profile_id", "user_id", "stage", "chapter_key", "attempt_status"],
            [
                f"self_v3_attempts.{k}"
                for k in ("id", "edition_id", "profile_id", "user_id", "stage", "chapter_key", "status")
            ],
            ondelete="CASCADE",
        ),
        CheckConstraint("stage='chapter' AND attempt_status='succeeded' AND chapter_key='research'"),
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    stage: Mapped[str] = mapped_column(String(32))
    attempt_status: Mapped[str] = mapped_column(String(32), default="succeeded")
    chapter_key: Mapped[str] = mapped_column(String(80))
    scope: Mapped[str] = mapped_column(String(16))
    portrait: Mapped[str] = mapped_column(Text)


class SelfPersonV1(_SelfChild, BaseModel):
    """Private personality synthesis between chart research and planning."""

    __tablename__ = "self_v3_person"
    __table_args__ = (
        UniqueConstraint("edition_id"),
        ForeignKeyConstraint(
            ["attempt_id", "edition_id", "profile_id", "user_id", "stage", "chapter_key", "attempt_status"],
            [
                f"self_v3_attempts.{k}"
                for k in ("id", "edition_id", "profile_id", "user_id", "stage", "chapter_key", "status")
            ],
            ondelete="CASCADE",
        ),
        CheckConstraint("stage='chapter' AND attempt_status='succeeded' AND chapter_key='person'"),
    )
    attempt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), index=True)
    stage: Mapped[str] = mapped_column(String(32))
    attempt_status: Mapped[str] = mapped_column(String(32), default="succeeded")
    chapter_key: Mapped[str] = mapped_column(String(80))
    scope: Mapped[str] = mapped_column(String(16))
    portrait: Mapped[str] = mapped_column(Text)
