# ruff: noqa: RUF001, E501
"""Astrotype v2 report generation background tasks."""

from __future__ import annotations

import asyncio
import hashlib
import json
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from time import perf_counter
from typing import Any, cast

import structlog
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.chart_engine import ephemeris
from app.chart_engine.chart import build_chart
from app.config import settings
from app.infrastructure.celery_async import check_worker_soft_timeout, run_async_in_worker
from app.infrastructure.database import async_session_factory
from app.modules.analytics.schemas import BusinessEventInput, EventType, Product
from app.modules.analytics.self_readiness import observe_self_readiness, stage_self_readiness
from app.modules.analytics.service import emit_business_event
from app.modules.astrotype_v2 import models
from app.modules.astrotype_v2.business_events import emit_self_generation_failure
from app.modules.astrotype_v2.chart_adapter import NatalTimingProvenance, build_natal_chart_rows, resolve_birth_utc
from app.modules.astrotype_v2.chart_persistence import persist_natal_chart_rows
from app.modules.astrotype_v2.fact_extractor import (
    build_aspect_fact_rows,
    build_balance_pattern_fact_rows,
    build_placement_fact_rows,
)
from app.modules.astrotype_v2.infographic_data import build_natal_infographic_data_row
from app.modules.astrotype_v2.interval_adaptive import LIMIT
from app.modules.astrotype_v2.interval_admission import Admission, admit
from app.modules.astrotype_v2.interval_snapshot import ProofContext
from app.modules.astrotype_v2.llm_segments import (
    DEFAULT_SEGMENT_PROMPT_VERSION,
    StructuredSegmentProviderAdapter,
    run_segment_generation_v2,
)
from app.modules.astrotype_v2.outline import ReportOutlineV2, build_report_outline_row, build_report_outline_v2
from app.modules.astrotype_v2.report_assembler import (
    build_deterministic_natal_report_row,
    build_natal_report_row,
    build_partial_natal_report_row,
)
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.schemas import ReportSegmentOutputV2, SectionRenderInputV2
from app.modules.astrotype_v2.segment_errors import segment_failure
from app.modules.astrotype_v2.segment_inputs import build_section_render_inputs_v2
from app.modules.astrotype_v2.segment_validation import SegmentValidationError
from app.modules.astrotype_v2.self_cutover import self_mode
from app.modules.astrotype_v2.synthesis import NatalSynthesisV2, build_natal_synthesis_row
from app.modules.astrotype_v2.time_domain import birth_domain
from app.modules.llm.exceptions import LLMError
from app.modules.llm.provider import get_llm_provider
from app.modules.profiles.models import PersonProfile, ProfileBirthDataRevision
from app.modules.profiles.observability import birth_data_refinement_telemetry
from workers.celery_app import app
from workers.tasks.self_jobs import run_self_job as run_self_job

_SOURCE_VERSION = "v2.0"
_SELF_HARD_LIMIT_SECONDS = max(settings.LLM_TIMEOUT_SECONDS * 4 + 120, 720)
_ENGINE_VERSION = "0.1.6"
_DETERMINISTIC_PROMPT_VERSION = "astrotype_v2_deterministic_local_v1"
_DETERMINISTIC_PROVIDER = "deterministic"
_DETERMINISTIC_MODEL = "v2-local-runtime"
_SAFE_REFINEMENT_LOG_STATUSES = {
    "deterministic_ready",
    "narrative_generating",
    "partial",
    "complete",
    "ready",
    "narrative_failed",
    "failed",
}
logger = structlog.get_logger()


def _log_generation_started(
    event_logger: Any,
    *,
    generation_id: str,
    revision_id: str | None,
    profile_id: str,
    user_id: str,
    force: bool,
) -> None:
    if revision_id is not None:
        event_logger.info(
            "birth_data_refinement_generation_started",
            generation_id=generation_id,
            revision_id=revision_id,
        )
        return
    event_logger.info(
        "astrotype_v2_generation_started",
        generation_id=generation_id,
        profile_id=profile_id,
        user_id=user_id,
        force=force,
    )


def _log_generation_finished(
    event_logger: Any,
    *,
    generation_id: str,
    revision_id: str | None,
    report_id: str,
    profile_id: str,
    status: str,
) -> None:
    if revision_id is not None:
        event_logger.info(
            "birth_data_refinement_generation_finished",
            generation_id=generation_id,
            revision_id=revision_id,
            status=status if status in _SAFE_REFINEMENT_LOG_STATUSES else "unknown",
        )
        return
    event_logger.info(
        "astrotype_v2_generation_finished",
        generation_id=generation_id,
        report_id=report_id,
        profile_id=profile_id,
        status=status,
    )


def _log_generation_narrative_failed(
    event_logger: Any,
    *,
    generation_id: str,
    revision_id: str | None,
    report_id: str,
    profile_id: str,
) -> None:
    if revision_id is not None:
        event_logger.error(
            "birth_data_refinement_generation_narrative_failed",
            generation_id=generation_id,
            revision_id=revision_id,
            error_code="narrative_generation_failed",
        )
        return
    event_logger.error(
        "astrotype_v2_generation_narrative_failed",
        generation_id=generation_id,
        report_id=report_id,
        profile_id=profile_id,
        error_code="narrative_generation_failed",
    )


def _log_generation_failed(
    event_logger: Any,
    *,
    generation_id: str,
    revision_id: str | None,
    profile_id: str,
    user_id: str,
) -> None:
    if revision_id is not None:
        event_logger.error(
            "birth_data_refinement_generation_failed",
            generation_id=generation_id,
            revision_id=revision_id,
            error_code="report_generation_failed",
        )
        return
    event_logger.exception(
        "astrotype_v2_generation_failed",
        generation_id=generation_id,
        profile_id=profile_id,
        user_id=user_id,
        error_code="report_generation_failed",
    )


@dataclass(frozen=True, slots=True)
class _RevisionChartInput:
    id: uuid.UUID
    birth_date: date
    birth_time: time | None
    birth_time_accuracy: str
    birth_place: str
    latitude: float
    longitude: float
    timezone: str


@app.task(  # type: ignore[untyped-decorator]
    name="astrotype_v2.generate_natal_report",
    bind=True,
    max_retries=settings.LLM_MAX_RETRIES,
    default_retry_delay=30,
    reject_on_worker_lost=True,
    soft_time_limit=max(settings.LLM_TIMEOUT_SECONDS * 4, 600),
    time_limit=_SELF_HARD_LIMIT_SECONDS,
)
def generate_natal_report_v2(
    self: object,
    *,
    profile_id: str,
    user_id: str,
    generation_id: str,
    revision_id: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Run the v2 generation pipeline outside the request lifecycle."""

    return run_async_in_worker(
        _generate_natal_report_v2_async(
            profile_id=profile_id,
            user_id=user_id,
            generation_id=generation_id,
            revision_id=revision_id,
            force=force,
        )
    )


@asynccontextmanager
async def _generation_session(generation_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
    async with async_session_factory() as session:
        engine = session.bind
        if not isinstance(engine, AsyncEngine):
            raise RuntimeError("Self generation requires an async PostgreSQL engine")
        # Keep one checked-out connection, not a transaction lock, across the worker's commits.
        # A process exit drops the connection and releases the lock without reissuing provider calls.
        async with engine.connect() as connection:
            params = _generation_lock_params(generation_id)
            try:
                await connection.execute(text("SELECT pg_advisory_lock(hashtextextended(:name, 0))"), params)
                await connection.commit()
                async with AsyncSession(bind=connection, expire_on_commit=False) as owned_session:
                    yield owned_session
                await connection.execute(text("SELECT pg_advisory_unlock(hashtextextended(:name, 0))"), params)
                await connection.commit()
            except BaseException:
                # Discard the physical connection: even a cancelled acquisition may have obtained the lock.
                await connection.invalidate()
                raise


def _generation_lock_params(generation_id: uuid.UUID) -> dict[str, str]:
    return {"name": f"astrotype-self-generation:{generation_id}"}


async def _emit_self_terminal(
    repository: AstrotypeV2Repository, *, report: models.NatalReport, generation_id: uuid.UUID, user_id: uuid.UUID
) -> None:
    if not settings.BUSINESS_MONITORING_ENABLED:
        return
    event_type = {
        "complete": EventType.REPORT_READY,
        "partial": EventType.REPORT_PARTIAL,
        "narrative_failed": EventType.REPORT_FAILED,
    }[report.status]
    occurred_at = (
        await repository.session.scalars(
            select(models.NatalReport.updated_at).where(models.NatalReport.id == report.id)
        )
    ).one()
    await emit_business_event(
        repository.session,
        BusinessEventInput(
            event_type=event_type,
            entity_id=generation_id if event_type is EventType.REPORT_FAILED else report.id,
            subject_id=user_id,
            product=Product.SELF,
            occurred_at=occurred_at,
        ),
    )


async def _fail_interrupted_narrative(
    repository: AstrotypeV2Repository, generation: models.NatalReportGeneration, report: models.NatalReport
) -> None:
    report.status = "narrative_failed"
    report.assembled_payload = report.assembled_payload | {
        "status": "narrative_failed",
        "error_code": "narrative_generation_failed",
    }
    await _persist_generation_status(
        repository=repository,
        generation_id=generation.generation_id,
        status="narrative_failed",
        report_id=report.id,
        diagnostics={"stage": "segments", "error_code": "narrative_worker_interrupted"},
    )
    await _emit_self_terminal(
        repository, report=report, generation_id=generation.generation_id, user_id=generation.user_id
    )


async def _publish_checkpointed_self_report(
    repository: AstrotypeV2Repository,
    *,
    report: models.NatalReport,
    generation_id: uuid.UUID,
    user_id: uuid.UUID,
    revision: ProfileBirthDataRevision | None,
) -> None:
    candidate = report.pending_publication
    if candidate is None or candidate.get("status") not in {"complete", "partial"}:
        raise RuntimeError("No valid Self publication candidate")
    report.status = candidate["status"]
    report.deterministic_payload = candidate["deterministic_payload"]
    report.narrative_payload = candidate["narrative_payload"]
    report.assembled_payload = candidate["assembled_payload"]
    report.pending_publication = None
    if revision is not None:
        revision.status = "ready"
        revision.error_code = None
    await _persist_generation_status(
        repository=repository,
        generation_id=generation_id,
        status=report.status,
        report_id=report.id,
        diagnostics={"stage": "assembled"},
    )
    await _emit_self_terminal(repository, report=report, generation_id=generation_id, user_id=user_id)


async def _recover_self_narrative(
    repository: AstrotypeV2Repository,
    generation: models.NatalReportGeneration,
    report: models.NatalReport,
) -> None:
    revision = await repository.session.scalar(
        select(ProfileBirthDataRevision)
        .where(
            ProfileBirthDataRevision.generation_id == generation.generation_id,
            ProfileBirthDataRevision.user_id == generation.user_id,
            ProfileBirthDataRevision.profile_id == generation.profile_id,
            ProfileBirthDataRevision.report_id == report.id,
        )
        .with_for_update()
    )
    if report.pending_publication is not None:
        await _publish_checkpointed_self_report(
            repository,
            report=report,
            generation_id=generation.generation_id,
            user_id=generation.user_id,
            revision=revision,
        )
    else:
        if revision is not None:
            revision.status = "deterministic_ready"
            revision.error_code = "narrative_generation_failed"
        await _fail_interrupted_narrative(repository, generation, report)


@app.task(name="astrotype_v2.reconcile_interrupted_narratives")  # type: ignore[untyped-decorator]
def reconcile_interrupted_narratives() -> int:
    # Allow older workers without the advisory guard to finish during a rolling restart.
    before = datetime.now(UTC) - timedelta(seconds=_SELF_HARD_LIMIT_SECONDS + 60)
    return run_async_in_worker(_reconcile_interrupted_narratives(before=before))


async def _reconcile_interrupted_narratives(*, before: datetime) -> int:
    generation = models.NatalReportGeneration
    report = models.NatalReport
    revision = ProfileBirthDataRevision
    stale_refinement = (
        (revision.status == "processing")
        & revision.report_id.is_(None)
        & (revision.dispatch_status == "dispatched")
        & (revision.dispatched_at < before)
        & (revision.updated_at < before)
    )
    # Age and broker acceptance do not prove worker execution. Only a committed
    # worker claim is eligible; refinements without a receipt belong to their dispatcher.
    abandoned = (
        (generation.status == "running") & generation.report_id.is_(None) & (revision.id.is_(None) | stale_refinement)
    )
    interrupted = (
        (generation.status == "narrative_generating")
        & (report.status == "narrative_generating")
        & (report.generation_id == generation.generation_id)
    )
    query = (
        select(generation, report, revision.id)
        .outerjoin(report, report.id == generation.report_id)
        .outerjoin(revision, revision.generation_id == generation.generation_id)
        .where(generation.updated_at < before, abandoned | interrupted)
    )
    async with async_session_factory() as db:
        candidates = list(
            (
                await db.scalars(
                    query.with_only_columns(generation.generation_id)
                    .order_by(generation.updated_at, generation.id)
                    .limit(100)
                )
            ).all()
        )
    recovered = 0
    for generation_id in candidates:
        try:
            async with async_session_factory.begin() as db:
                if await self_mode(db) != "legacy":
                    break
                if not await db.scalar(
                    text("SELECT pg_try_advisory_xact_lock(hashtextextended(:name, 0))"),
                    _generation_lock_params(generation_id),
                ):
                    continue
                rows = (
                    await db.execute(
                        query.where(generation.generation_id == generation_id).with_for_update(
                            of=generation, skip_locked=True
                        )
                    )
                ).one_or_none()
                if rows is None:
                    continue
                job, foundation, revision_id = rows
                if foundation is None:
                    diagnostics = {"stage": "pipeline", "error_code": "self_worker_interrupted"}
                    if revision_id is not None:
                        # Recheck under the revision lock as well: a dispatch update may have won
                        # between reading the candidate and taking ownership of the revision.
                        abandoned_revision = await db.scalar(
                            select(revision)
                            .where(
                                revision.id == revision_id,
                                revision.user_id == job.user_id,
                                revision.profile_id == job.profile_id,
                                stale_refinement,
                            )
                            .with_for_update(skip_locked=True)
                        )
                        if abandoned_revision is None:
                            continue
                        abandoned_revision.status = "failed"
                        abandoned_revision.error_code = "report_generation_failed"
                        diagnostics.update(source="birth_data_refinement", error_code="self_refinement_interrupted")
                    job.status = "failed"
                    job.diagnostics = diagnostics
                    await emit_self_generation_failure(db, job)
                else:
                    await _recover_self_narrative(AstrotypeV2Repository(db), job, foundation)
        except Exception:
            logger.warning("astrotype_v2_generation_recovery_failed", generation_id=str(generation_id))
        else:
            recovered += 1
    # Also recovers proofs for already terminal foundations, without replaying generation.
    await observe_self_readiness(async_session_factory)
    return recovered


async def _generate_natal_report_v2_async(
    *,
    profile_id: str,
    user_id: str,
    generation_id: str,
    revision_id: str | None = None,
    force: bool = False,
) -> dict[str, Any]:
    """Build and persist a ready natal-only v2 report for one owned profile."""

    profile_uuid = uuid.UUID(profile_id)
    user_uuid = uuid.UUID(user_id)
    generation_uuid = uuid.UUID(generation_id)
    revision_uuid = uuid.UUID(revision_id) if revision_id is not None else None
    refinement_started = perf_counter() if revision_uuid is not None else None
    retired = {
        "contract_version": "astrotype_v2_generation_task_v1",
        "generation_id": generation_id,
        "profile_id": profile_id,
        "status": "retired",
        "force": force,
    }
    async with _generation_session(generation_uuid) as db:
        if await self_mode(db) != "legacy":
            return retired
        repository = AstrotypeV2Repository(db)
        revision: ProfileBirthDataRevision | None = None
        generation_query = None
        if revision_uuid is None:
            generation_query = (
                select(models.NatalReportGeneration)
                .where(
                    models.NatalReportGeneration.generation_id == generation_uuid,
                    models.NatalReportGeneration.user_id == user_uuid,
                    models.NatalReportGeneration.profile_id == profile_uuid,
                )
                .with_for_update()
                .execution_options(populate_existing=True)
            )
            generation = await db.scalar(generation_query)
            if generation is None:
                raise ValueError("Generation not found")
            if generation.status == "failed" and generation.report_id is None:
                return {
                    "contract_version": "astrotype_v2_generation_task_v1",
                    "generation_id": generation_id,
                    "profile_id": profile_id,
                    "status": "failed",
                    "force": force,
                }
            if generation.report_id is None:
                await _persist_generation_status(
                    repository=repository,
                    generation_id=generation_uuid,
                    status="running",
                    diagnostics={"force": force, "stage": "started"},
                )
                await db.commit()
                if await self_mode(db) != "legacy":
                    return retired
                # Preserve visible running status, then reclaim and re-read before building the foundation.
                generation = await db.scalar(generation_query)
                if generation is None:
                    raise ValueError("Generation not found")
            if generation.report_id is not None:
                existing = await repository.get_report(generation.report_id)
                if existing is None:
                    raise ValueError("Generation report not found")
                if generation.status == "narrative_generating" and existing.status == "narrative_generating":
                    # The prior delivery no longer owns the connection. Its provider outcome may
                    # be unknown; preserve the calculation and do not replay the paid work.
                    await _recover_self_narrative(repository, generation, existing)
                    await db.commit()
                return _task_payload(
                    generation_id=generation_id,
                    profile_id=profile_uuid,
                    report=existing,
                    status=generation.status,
                    force=force,
                )
        try:
            _log_generation_started(
                logger,
                generation_id=generation_id,
                revision_id=revision_id,
                profile_id=profile_id,
                user_id=user_id,
                force=force,
            )
            if revision_uuid is not None:
                revision = await _claim_refinement_revision(
                    db,
                    revision_id=revision_uuid,
                    generation_id=generation_uuid,
                    profile_id=profile_uuid,
                    user_id=user_uuid,
                )
                if revision.status in {"deterministic_ready", "ready", "failed"}:
                    existing = await repository.get_report(revision.report_id) if revision.report_id else None
                    if existing is not None:
                        generation = await repository.get_generation(generation_uuid)
                        if (
                            generation is not None
                            and generation.report_id == existing.id
                            and generation.status == existing.status == "narrative_generating"
                        ):
                            await _recover_self_narrative(repository, generation, existing)
                            await db.commit()
                        return _task_payload(
                            generation_id=generation_id,
                            profile_id=profile_uuid,
                            report=existing,
                            status=revision.status,
                            force=force,
                        )
                    if revision.status == "failed":
                        return {
                            "contract_version": "astrotype_v2_generation_task_v1",
                            "generation_id": generation_id,
                            "profile_id": str(profile_uuid),
                            "status": "failed",
                            "force": force,
                        }
                revision.status = "processing"
                revision.error_code = None
                await _persist_generation_status(
                    repository=repository,
                    generation_id=generation_uuid,
                    status="running",
                    diagnostics={"force": force, "stage": "started", "source": "birth_data_refinement"},
                )
                # Persist evidence of delivery before any foundation work. The session
                # advisory lock still owns execution while dispatch records its receipt independently.
                await db.commit()
                if await self_mode(db) != "legacy":
                    return retired
            existing_report = await repository.get_latest_report_for_profile(
                profile_id=profile_uuid,
                user_id=user_uuid,
            )
            if existing_report is not None and not force and revision is None:
                await _persist_generation_status(
                    repository=repository,
                    generation_id=generation_uuid,
                    status="already_exists",
                    report_id=existing_report.id,
                    diagnostics={"stage": "existing_report_reused"},
                )
                await db.commit()
                logger.info(
                    "astrotype_v2_generation_reused_existing_report",
                    generation_id=generation_id,
                    report_id=str(existing_report.id),
                    profile_id=profile_id,
                )
                return _task_payload(
                    generation_id=generation_id,
                    profile_id=profile_uuid,
                    report=existing_report,
                    status="already_exists",
                    force=force,
                )
            if not force and revision is None:
                existing_report = await _wait_for_existing_report(
                    repository=repository,
                    profile_id=profile_uuid,
                    user_id=user_uuid,
                )
                if existing_report is not None:
                    await _persist_generation_status(
                        repository=repository,
                        generation_id=generation_uuid,
                        status="already_exists",
                        report_id=existing_report.id,
                        diagnostics={"stage": "existing_report_reused_after_wait"},
                    )
                    await db.commit()
                    logger.info(
                        "astrotype_v2_generation_reused_existing_report_after_wait",
                        generation_id=generation_id,
                        report_id=str(existing_report.id),
                        profile_id=profile_id,
                    )
                    return _task_payload(
                        generation_id=generation_id,
                        profile_id=profile_uuid,
                        report=existing_report,
                        status="already_exists",
                        force=force,
                    )

            profile = await _load_profile(db, profile_id=profile_uuid, user_id=user_uuid)
            chart_input = (
                _chart_input_from_revision(profile=profile, revision=revision) if revision is not None else profile
            )
            chart = await _get_or_create_chart(repository=repository, profile=chart_input, user_id=user_uuid)
            positions = await repository.list_planet_positions_for_chart(chart.id)
            houses = await repository.list_houses_for_chart(chart.id)
            aspects = await repository.list_aspects_for_chart(chart.id)
            balances = await repository.list_balances_for_chart(chart.id)
            patterns = await repository.list_patterns_for_chart(chart.id)

            facts = await repository.list_facts_for_chart(chart.id)
            if not facts:
                facts, evidence = await _create_fact_rows(
                    repository=repository,
                    chart_id=chart.id,
                    positions=positions,
                    aspects=aspects,
                    balances=balances,
                    patterns=patterns,
                )
            else:
                evidence = [row for fact in facts for row in await repository.list_fact_evidence(fact.id)]

            synthesis = await repository.get_synthesis_for_chart(chart.id)
            if synthesis is None:
                synthesis = build_natal_synthesis_row(
                    chart_id=chart.id,
                    facts=facts,
                    facts_version=f"facts:{_SOURCE_VERSION}",
                    source_version=_SOURCE_VERSION,
                )
                await repository.add(synthesis)
                await repository.flush()

            outline = await repository.get_outline_for_chart(chart.id)
            if outline is None:
                outline = build_report_outline_row(
                    synthesis=_synthesis_contract(chart.id, synthesis),
                    source_version=_SOURCE_VERSION,
                )
                await repository.add(outline)
                await repository.flush()

            infographic = await repository.get_infographic_data_for_chart(chart.id)
            if infographic is None:
                infographic = build_natal_infographic_data_row(
                    chart_id=chart.id,
                    positions=positions,
                    houses=houses,
                    aspects=aspects,
                    balances=balances,
                    facts=facts,
                    evidence=evidence,
                    source_version=_SOURCE_VERSION,
                )
                await repository.add(infographic)
                await repository.flush()

            next_version = await repository.next_report_version_for_profile(
                profile_id=profile_uuid,
                user_id=user_uuid,
            )
            report = build_deterministic_natal_report_row(
                chart_id=chart.id,
                synthesis_row=synthesis,
                outline_row=outline,
                infographic_row=infographic,
                previous_version=next_version - 1,
            )
            report.generation_id = generation_uuid
            await repository.add(report)
            await repository.flush()

            report_id = report.id
            deterministic_payload = dict(report.assembled_payload or {})
            report.status = "narrative_generating"
            report.assembled_payload = report.assembled_payload | {"status": "narrative_generating"}
            await _persist_generation_status(
                repository=repository,
                generation_id=generation_uuid,
                status="narrative_generating",
                report_id=report_id,
                diagnostics={"stage": "segments"},
            )
            if revision is not None:
                revision.chart_id = chart.id
                revision.report_id = report_id
                revision.status = "deterministic_ready"
                revision.error_code = None
                await repository.activate_report(
                    profile_id=profile_uuid,
                    user_id=user_uuid,
                    report_id=report_id,
                )
            await repository.flush()
            readiness_event_id = None
            if settings.BUSINESS_MONITORING_ENABLED:
                # The fact/outbox commit with the foundation; occurred_at is not D7 proof.
                readiness = await emit_business_event(
                    db,
                    BusinessEventInput(
                        event_type=EventType.BASIC_REPORT_READY,
                        entity_id=report_id,
                        subject_id=user_uuid,
                        product=Product.SELF,
                        occurred_at=report.created_at,
                    ),
                )
                if readiness is not None:
                    readiness_event_id = readiness.id
                    await stage_self_readiness(
                        db,
                        event_id=readiness_event_id,
                        report_id=report_id,
                        owner_id=user_uuid,
                        generation_id=generation_uuid,
                    )
            await db.commit()
            if readiness_event_id is not None:
                await observe_self_readiness(async_session_factory, event_id=readiness_event_id)

            publishing_terminal = False
            try:
                if await self_mode(db) != "legacy":
                    return retired
                segments = await _ensure_ready_segments(
                    repository=repository,
                    chart_id=chart.id,
                    outline=outline,
                    synthesis=_synthesis_contract(chart.id, synthesis),
                )
                if _all_required_segments_ready(outline=outline, segments=segments):
                    complete_report = build_natal_report_row(
                        chart_id=chart.id,
                        synthesis_row=synthesis,
                        outline_row=outline,
                        infographic_row=infographic,
                        segment_rows=segments,
                        previous_version=report.version - 1,
                    )
                else:
                    complete_report = build_partial_natal_report_row(
                        chart_id=chart.id,
                        synthesis_row=synthesis,
                        outline_row=outline,
                        infographic_row=infographic,
                        segment_rows=segments,
                        previous_version=report.version - 1,
                    )
                publishing_terminal = True
                # Keep the exact validated result private and durable before attempting publication.
                # The report stays usable at its deterministic tier until the terminal event can commit.
                report.pending_publication = {
                    "status": complete_report.status,
                    "deterministic_payload": complete_report.deterministic_payload,
                    "narrative_payload": complete_report.narrative_payload,
                    "assembled_payload": complete_report.assembled_payload,
                }
                await _persist_generation_status(
                    repository=repository,
                    generation_id=generation_uuid,
                    status="narrative_generating",
                    report_id=report_id,
                    diagnostics={"stage": "publication_pending"},
                )
                await db.commit()
                if await self_mode(db) != "legacy":
                    return retired
                await _publish_checkpointed_self_report(
                    repository,
                    report=report,
                    generation_id=generation_uuid,
                    user_id=user_uuid,
                    revision=revision,
                )
                await db.commit()
                if refinement_started is not None:
                    birth_data_refinement_telemetry.record_generation_duration(perf_counter() - refinement_started)
                _log_generation_finished(
                    logger,
                    generation_id=generation_id,
                    revision_id=revision_id,
                    report_id=str(report_id),
                    profile_id=profile_id,
                    status=report.status,
                )
                return _task_payload(
                    generation_id=generation_id,
                    profile_id=profile_uuid,
                    report=report,
                    status=report.status,
                    force=force,
                )
            except Exception:
                if publishing_terminal:
                    raise  # A persistence failure is not a narrative failure.
                if isinstance(db.bind, AsyncConnection) and db.bind.invalidated:
                    raise  # The connection-scoped delivery guard was lost; do not reconnect to publish.
                await db.rollback()
                if await self_mode(db) != "legacy":
                    return retired
                failed_report = await repository.get_report(report_id)
                if failed_report is None:
                    raise
                failed_report.status = "narrative_failed"
                failed_report.assembled_payload = deterministic_payload | {
                    "status": "narrative_failed",
                    "error_code": "narrative_generation_failed",
                }
                await _persist_generation_status(
                    repository=repository,
                    generation_id=generation_uuid,
                    status="narrative_failed",
                    report_id=report_id,
                    diagnostics={"stage": "segments", "error_code": "narrative_generation_failed"},
                )
                if revision_uuid is not None:
                    failed_revision = await db.scalar(
                        select(ProfileBirthDataRevision).where(ProfileBirthDataRevision.id == revision_uuid)
                    )
                    if failed_revision is not None:
                        failed_revision.status = "deterministic_ready"
                        failed_revision.error_code = "narrative_generation_failed"
                await repository.flush()
                await _emit_self_terminal(
                    repository, report=failed_report, generation_id=generation_uuid, user_id=user_uuid
                )
                await db.commit()
                if refinement_started is not None:
                    birth_data_refinement_telemetry.record_generation_duration(perf_counter() - refinement_started)
                    birth_data_refinement_telemetry.record_generation_failure("narrative_generation_failed")
                _log_generation_narrative_failed(
                    logger,
                    generation_id=generation_id,
                    revision_id=revision_id,
                    report_id=str(report_id),
                    profile_id=profile_id,
                )
                return _task_payload(
                    generation_id=generation_id,
                    profile_id=profile_uuid,
                    report=failed_report,
                    status="narrative_failed",
                    force=force,
                )
        except Exception:
            if isinstance(db.bind, AsyncConnection) and db.bind.invalidated:
                raise
            await db.rollback()
            if await self_mode(db) != "legacy":
                return retired
            if generation_query is not None:
                # A competing delivery may have completed while this one was rolling back.
                generation = await db.scalar(generation_query)
            else:
                generation = await repository.get_generation(generation_uuid)
            if generation is not None and generation.report_id is None and generation.status != "failed":
                generation.status = "failed"
                generation.diagnostics = {"stage": "pipeline", "error": "generation aborted"}
                await emit_self_generation_failure(db, generation)
            if revision_uuid is not None:
                failed_revision = await db.scalar(
                    select(ProfileBirthDataRevision).where(ProfileBirthDataRevision.id == revision_uuid)
                )
                if failed_revision is not None and failed_revision.status not in {"deterministic_ready", "ready"}:
                    failed_revision.status = "failed"
                    failed_revision.error_code = "report_generation_failed"
            await db.commit()
            if refinement_started is not None:
                birth_data_refinement_telemetry.record_generation_duration(perf_counter() - refinement_started)
                birth_data_refinement_telemetry.record_generation_failure("report_generation_failed")
            _log_generation_failed(
                logger,
                generation_id=generation_id,
                revision_id=revision_id,
                profile_id=profile_id,
                user_id=user_id,
            )
            raise


async def _load_profile(db: Any, *, profile_id: uuid.UUID, user_id: uuid.UUID) -> PersonProfile:
    result = await db.execute(
        select(PersonProfile).where(PersonProfile.id == profile_id, PersonProfile.user_id == user_id)
    )
    profile = result.scalar_one_or_none()
    if profile is None:
        raise ValueError("Profile not found")
    return cast(PersonProfile, profile)


async def _claim_refinement_revision(
    db: Any,
    *,
    revision_id: uuid.UUID,
    generation_id: uuid.UUID,
    profile_id: uuid.UUID,
    user_id: uuid.UUID,
) -> ProfileBirthDataRevision:
    """Lock and validate the durable revision before creating any artifacts."""

    revision = await db.scalar(
        select(ProfileBirthDataRevision)
        .where(
            ProfileBirthDataRevision.id == revision_id,
            ProfileBirthDataRevision.generation_id == generation_id,
            ProfileBirthDataRevision.profile_id == profile_id,
            ProfileBirthDataRevision.user_id == user_id,
        )
        .with_for_update()
    )
    if revision is None:
        raise ValueError("Birth-data revision not found")
    return cast(ProfileBirthDataRevision, revision)


def _chart_input_from_revision(*, profile: PersonProfile, revision: ProfileBirthDataRevision) -> _RevisionChartInput:
    """Rebuild from the committed immutable snapshot, not later profile mutations."""

    snapshot = revision.new_snapshot
    birth_time_value = snapshot["birth_time"]
    snapshot_birth_time = time.fromisoformat(birth_time_value) if isinstance(birth_time_value, str) else None
    return _RevisionChartInput(
        id=profile.id,
        birth_date=profile.birth_date,
        birth_time=snapshot_birth_time,
        birth_time_accuracy=str(snapshot["birth_time_accuracy"]),
        birth_place=str(snapshot["birth_place"]),
        latitude=float(snapshot["latitude"]),
        longitude=float(snapshot["longitude"]),
        timezone=str(snapshot["timezone"]),
    )


async def _wait_for_existing_report(
    *,
    repository: AstrotypeV2Repository,
    profile_id: uuid.UUID,
    user_id: uuid.UUID,
) -> models.NatalReport | None:
    """Give an in-flight force generation a chance to commit before non-force work starts."""

    for _ in range(10):
        await asyncio.sleep(0.25)
        existing_report = await repository.get_latest_report_for_profile(profile_id=profile_id, user_id=user_id)
        if existing_report is not None:
            return existing_report
    return None


def prepare_self_v3_evidence(
    profile: PersonProfile | _RevisionChartInput,
    *,
    accepts_core: Callable[[dict[str, object]], bool],
    zone_version: str,
    tolerance: timedelta | None = None,
    bounds: tuple[datetime, datetime] | None = None,
    budget: int = LIMIT,
) -> Admission:
    """CPU-bound S02 preflight, before planning or provider dispatch. S03 supplies core policy."""
    domain = birth_domain(
        profile.birth_date,
        profile.timezone,
        profile.birth_time_accuracy,
        profile.birth_time,
        tolerance=tolerance,
        bounds=bounds,
    )
    engine_version = ephemeris.strict_engine_version()
    source = _stable_hash(
        {
            "profile": str(profile.id),
            "lat": profile.latitude,
            "lon": profile.longitude,
            "date": profile.birth_date.isoformat(),
            "clock": str(profile.birth_time),
            "bounds": str(bounds),
            "tolerance": str(tolerance),
        }
    )
    context = ProofContext(domain, zone_version, f"{_ENGINE_VERSION}:swiss:{engine_version}", "self-claims-v1", source)
    return admit(context, profile.latitude, profile.longitude, accepts_core, budget)


async def prepare_self_v3_chart(
    *, repository: AstrotypeV2Repository, profile: PersonProfile | _RevisionChartInput, user_id: uuid.UUID
) -> models.NatalChart:
    """Exact-only chart persistence. Use prepare_self_v3_evidence for admission."""
    timing = NatalTimingProvenance(profile.birth_time_accuracy, profile.birth_time)
    expected = resolve_birth_utc(profile.birth_date, timing.require_self_v3_time(), profile.timezone)
    chart = await _get_or_create_chart(repository=repository, profile=profile, user_id=user_id)
    if (chart.calculation_payload or {}).get(
        "birth_time_proof"
    ) != timing.as_payload() or chart.birth_datetime_utc != expected:
        raise ValueError("birth_time_clarification_required")
    return chart


async def _get_or_create_chart(
    *,
    repository: AstrotypeV2Repository,
    profile: PersonProfile | _RevisionChartInput,
    user_id: uuid.UUID,
) -> models.NatalChart:
    if profile.latitude == 0.0 and profile.longitude == 0.0:
        raise ValueError("Координаты места рождения не определены. Укажите место рождения в профиле.")
    birth_time = profile.birth_time or time(12, 0)
    birth_dt_utc = resolve_birth_utc(profile.birth_date, birth_time, profile.timezone)
    input_payload = {
        "profile_id": str(profile.id),
        "birth_date": profile.birth_date.isoformat(),
        "birth_time": birth_time.isoformat(),
        "birth_time_accuracy": profile.birth_time_accuracy,
        "birth_place": profile.birth_place,
        "latitude": profile.latitude,
        "longitude": profile.longitude,
        "timezone": profile.timezone,
    }
    input_hash = _stable_hash(input_payload)
    existing_chart = await repository.get_chart_by_profile_engine_input(
        profile_id=profile.id,
        engine_version=_ENGINE_VERSION,
        input_hash=input_hash,
    )
    if existing_chart is not None:
        return existing_chart

    chart_data = build_chart(
        birth_datetime=birth_dt_utc,
        latitude=profile.latitude,
        longitude=profile.longitude,
        timezone_name=profile.timezone,
    )
    rows = build_natal_chart_rows(
        chart_data=chart_data,
        user_id=user_id,
        profile_id=profile.id,
        engine_version=_ENGINE_VERSION,
        input_hash=input_hash,
        timing_provenance=NatalTimingProvenance(
            birth_time_accuracy=profile.birth_time_accuracy,
            birth_time=profile.birth_time,
        ),
    )
    await persist_natal_chart_rows(repository, rows)
    if settings.BUSINESS_MONITORING_ENABLED and settings.BUSINESS_NATAL_CHART_CAPTURE_ENABLED:
        # A cache hit returns above: neither report regeneration nor later enablement
        # retroactively creates this fact. The caller commits the normalized chart,
        # its report/infographic foundation and this fact/outbox before narrative.
        await emit_business_event(
            repository.session,
            BusinessEventInput(
                event_type=EventType.NATAL_CHART_CREATED,
                entity_id=rows.chart.id,
                subject_id=rows.chart.user_id,
                product=Product.SELF,
                occurred_at=datetime.now(UTC),
            ),
        )
    return rows.chart


async def _persist_generation_status(
    *,
    repository: AstrotypeV2Repository,
    generation_id: uuid.UUID,
    status: str,
    report_id: uuid.UUID | None = None,
    diagnostics: dict[str, Any] | None = None,
) -> None:
    generation = await repository.get_generation(generation_id)
    if generation is None:
        return
    generation.status = status
    if report_id is not None:
        generation.report_id = report_id
    if diagnostics:
        generation.diagnostics = {**dict(generation.diagnostics or {}), **diagnostics}
    await repository.flush()


async def _create_fact_rows(
    *,
    repository: AstrotypeV2Repository,
    chart_id: uuid.UUID,
    positions: list[models.NatalPlanetPosition],
    aspects: list[models.NatalAspect],
    balances: list[models.NatalChartBalance],
    patterns: list[models.NatalChartPattern],
) -> tuple[list[models.NatalFact], list[models.NatalFactEvidence]]:
    placement_facts, placement_evidence = build_placement_fact_rows(chart_id=chart_id, positions=positions)
    balance_facts, balance_evidence = build_balance_pattern_fact_rows(
        chart_id=chart_id,
        placements=placement_facts,
        balances=balances,
        patterns=patterns,
    )
    aspect_facts, aspect_evidence = await build_aspect_fact_rows(
        repository,
        chart_id=chart_id,
        aspects=aspects,
    )
    facts = [*placement_facts, *balance_facts, *aspect_facts]
    evidence = [*placement_evidence, *balance_evidence, *aspect_evidence]
    await repository.add_many(facts)
    await repository.add_many(evidence)
    await repository.flush()
    return facts, evidence


async def _ensure_ready_segments(
    *,
    repository: AstrotypeV2Repository,
    chart_id: uuid.UUID,
    outline: models.ReportOutline,
    synthesis: NatalSynthesisV2,
) -> list[models.ReportSegmentGeneration]:
    existing_segments = await repository.list_segments_for_outline(outline.id)
    if settings.LLM_ENABLED:
        return await _ensure_llm_segments(
            repository=repository,
            outline=outline,
            synthesis=synthesis,
            existing_segments=existing_segments,
        )
    return await _ensure_deterministic_segments(
        repository=repository,
        chart_id=chart_id,
        outline=outline,
        synthesis=synthesis,
        existing_segments=existing_segments,
    )


async def _ensure_llm_segments(
    *,
    repository: AstrotypeV2Repository,
    outline: models.ReportOutline,
    synthesis: NatalSynthesisV2,
    existing_segments: list[models.ReportSegmentGeneration],
) -> list[models.ReportSegmentGeneration]:
    by_key = {segment.section_key: segment for segment in existing_segments}
    llm_provider = get_llm_provider()
    segment_provider = StructuredSegmentProviderAdapter(
        provider=llm_provider,
        provider_name=settings.LLM_PROVIDER,
        model_name=settings.LLM_MODEL,
    )
    section_inputs = build_section_render_inputs_v2(
        outline=_outline_contract_from_row(outline=outline, synthesis=synthesis),
        synthesis=synthesis,
    )
    generation_inputs = [
        section_input
        for section_input in section_inputs
        if not (
            (existing := by_key.get(section_input.section_id)) is not None
            and existing.status == "ready"
            and existing.provider == settings.LLM_PROVIDER
            and existing.model == settings.LLM_MODEL
        )
    ]
    running_segments = [
        _running_segment(section_input=section_input, outline_id=outline.id) for section_input in generation_inputs
    ]
    new_running_segments = _upsert_segments(existing_by_key=by_key, new_segments=running_segments)
    if new_running_segments:
        await repository.add_many(new_running_segments)
    if running_segments:
        await repository.flush()
        await repository.session.commit()

    # The running marker was committed separately. Reacquire permission for
    # the whole bounded batch (including any provider-internal retries).
    if await self_mode(repository.session) != "legacy":
        raise RuntimeError("self_v2_retired")

    async def generate(section_input: SectionRenderInputV2) -> models.ReportSegmentGeneration:
        check_worker_soft_timeout()
        return await _generate_llm_segment_safely(
            provider=segment_provider,
            section_input=section_input,
            outline_id=outline.id,
        )

    async with asyncio.TaskGroup() as group:
        tasks = [group.create_task(generate(section_input)) for section_input in generation_inputs]
    generated_segments = [task.result() for task in tasks]
    # Give a waiting drain priority over result persistence. No child shares
    # the SQLAlchemy session and no result has been applied yet.
    await repository.session.commit()
    if await self_mode(repository.session) != "legacy":
        raise RuntimeError("self_v2_retired")

    new_segments = _upsert_segments(existing_by_key=by_key, new_segments=generated_segments)
    if new_segments:
        await repository.add_many(new_segments)
    await repository.flush()
    existing_segments = await repository.list_segments_for_outline(outline.id)
    return existing_segments


async def _generate_llm_segment_safely(
    *,
    provider: Any,
    section_input: Any,
    outline_id: uuid.UUID,
) -> models.ReportSegmentGeneration:
    try:
        return await run_segment_generation_v2(
            provider=provider,
            section_input=section_input,
            outline_id=outline_id,
        )
    except SegmentValidationError as exc:
        return _failed_segment(
            section_input=section_input,
            outline_id=outline_id,
            status="failed_validation",
            exc=exc,
        )
    except Exception as exc:
        return _failed_segment(
            section_input=section_input,
            outline_id=outline_id,
            status="failed_provider",
            exc=exc,
        )


def _running_segment(*, section_input: Any, outline_id: uuid.UUID) -> models.ReportSegmentGeneration:
    return models.ReportSegmentGeneration(
        chart_id=section_input.chart_id,
        outline_id=outline_id,
        section_key=section_input.section_id,
        status="running",
        provider=settings.LLM_PROVIDER,
        model=settings.LLM_MODEL,
        prompt_version=DEFAULT_SEGMENT_PROMPT_VERSION,
        payload={"request": section_input.to_payload(), "request_hash": _stable_hash(section_input.to_payload())},
        error=None,
    )


def _failed_segment(
    *,
    section_input: Any,
    outline_id: uuid.UUID,
    status: str,
    exc: Exception,
) -> models.ReportSegmentGeneration:
    failure = segment_failure(status, exc.code if isinstance(exc, LLMError) else None)
    if failure is None:
        raise ValueError("Invalid failure status")
    request_payload = section_input.to_payload()
    return models.ReportSegmentGeneration(
        chart_id=section_input.chart_id,
        outline_id=outline_id,
        section_key=section_input.section_id,
        status=status,
        provider=settings.LLM_PROVIDER,
        model=settings.LLM_MODEL,
        prompt_version=DEFAULT_SEGMENT_PROMPT_VERSION,
        payload={
            "request": request_payload,
            "request_hash": _stable_hash(request_payload),
            "error": failure,
        },
        error=failure["code"],
    )


def _upsert_segments(
    *,
    existing_by_key: dict[str, models.ReportSegmentGeneration],
    new_segments: list[models.ReportSegmentGeneration],
) -> list[models.ReportSegmentGeneration]:
    created: list[models.ReportSegmentGeneration] = []
    for segment in new_segments:
        existing = existing_by_key.get(segment.section_key)
        if existing is not None:
            existing.status = segment.status
            existing.provider = segment.provider
            existing.model = segment.model
            existing.prompt_version = segment.prompt_version
            existing.payload = segment.payload
            existing.error = segment.error
            continue
        existing_by_key[segment.section_key] = segment
        created.append(segment)
    return created


def _all_required_segments_ready(
    *, outline: models.ReportOutline, segments: list[models.ReportSegmentGeneration]
) -> bool:
    required_section_keys = outline.section_keys or [
        str(section["id"]) for section in outline.outline.get("sections", []) if "id" in section
    ]
    by_key = {segment.section_key: segment for segment in segments}
    return bool(required_section_keys) and all(
        (segment := by_key.get(section_key)) is not None and segment.status == "ready"
        for section_key in required_section_keys
    )


async def _ensure_deterministic_segments(
    *,
    repository: AstrotypeV2Repository,
    chart_id: uuid.UUID,
    outline: models.ReportOutline,
    synthesis: NatalSynthesisV2,
    existing_segments: list[models.ReportSegmentGeneration],
) -> list[models.ReportSegmentGeneration]:
    by_key = {segment.section_key: segment for segment in existing_segments}
    section_plans = outline.outline.get("sections", []) if isinstance(outline.outline, dict) else []
    new_segments: list[models.ReportSegmentGeneration] = []
    for section in section_plans:
        section_id = str(section.get("id"))
        if section.get("grounding_status") == "skipped":
            continue
        existing = by_key.get(section_id)
        output = _segment_output(section=section, synthesis=synthesis)
        response_payload = output.model_dump(mode="json")
        payload = {
            "request_hash": _stable_hash({"section": section}),
            "response_hash": _stable_hash(response_payload),
            "response": response_payload,
        }
        if existing is not None:
            existing.status = "ready"
            existing.provider = _DETERMINISTIC_PROVIDER
            existing.model = _DETERMINISTIC_MODEL
            existing.prompt_version = _DETERMINISTIC_PROMPT_VERSION
            existing.payload = payload
            existing.error = None
            continue
        new_segments.append(
            models.ReportSegmentGeneration(
                chart_id=chart_id,
                outline_id=outline.id,
                section_key=section_id,
                status="ready",
                provider=_DETERMINISTIC_PROVIDER,
                model=_DETERMINISTIC_MODEL,
                prompt_version=_DETERMINISTIC_PROMPT_VERSION,
                payload=payload,
                error=None,
            )
        )
    if new_segments:
        await repository.add_many(new_segments)
        await repository.flush()
        existing_segments = await repository.list_segments_for_outline(outline.id)
    return existing_segments


def _segment_output(*, section: dict[str, Any], synthesis: NatalSynthesisV2) -> ReportSegmentOutputV2:
    section_id = str(section.get("id"))
    title = str(section.get("title") or section_id.replace("_", " ").title())
    owned_theme_ids = [str(item) for item in section.get("owned_theme_ids", [])]
    if not owned_theme_ids and synthesis.dominant_themes:
        owned_theme_ids = [synthesis.dominant_themes[0].id]
    evidence_ids = [str(item) for item in section.get("evidence_ids", [])]
    theme_by_id = {theme.id: theme for theme in synthesis.dominant_themes}
    if not evidence_ids and owned_theme_ids:
        evidence_ids = list(theme_by_id.get(owned_theme_ids[0], synthesis.dominant_themes[0]).evidence_ids)
    owned_themes = [theme_by_id[theme_id] for theme_id in owned_theme_ids if theme_id in theme_by_id]
    body = _deterministic_section_body(section_id=section_id, themes=owned_themes)
    return ReportSegmentOutputV2(
        section_id=section_id,
        title=title,
        body=body,
        covered_theme_ids=owned_theme_ids,
        evidence_ids=evidence_ids,
        continuation_complete=True,
        notes=["generated by local deterministic v2 worker"],
    )


def _deterministic_section_body(*, section_id: str, themes: list[Any]) -> str:
    placements = _placements_from_themes(themes)
    aspects = _aspects_from_themes(themes)
    balances = _balances_from_themes(themes)
    top_houses = _top_balance_keys(balances, "house", limit=2)
    top_elements = _top_balance_keys(balances, "element", limit=2)
    top_modalities = _top_balance_keys(balances, "modality", limit=1)

    if section_id == "core_pattern":
        asc = _placement_text(placements, "ascendant")
        sun = _placement_text(placements, "sun")
        moon = _placement_text(placements, "moon")
        mercury = _placement_text(placements, "mercury")
        mars = _placement_text(placements, "mars")
        core_points = [item for item in [asc, sun, moon] if item]
        mental_points = [item for item in [mercury, mars] if item]
        aspect_text = _aspect_sentence(aspects)
        element_text = _balance_sentence(top_elements, "стихия")
        modality_text = _balance_sentence(top_modalities, "модальность")
        house_text = _house_sentence(top_houses)
        return "\n\n".join(
            [
                (
                    "Ядро личности в этом отчёте — не отдельный тип и не ярлык. Это главная связка карты: "
                    "как человек входит в контакт, что держит его самоощущение и через какой внутренний ритм он "
                    "собирает решения. В этой карте основу задают "
                    f"{_join_ru(core_points) or 'ключевые личные точки карты'}."
                ),
                (
                    "Первое впечатление и способ действовать не обязаны совпадать с тем, что происходит внутри. "
                    f"{_core_sentence(asc, 'Асцендент показывает первичную реакцию на мир')}; "
                    f"{_core_sentence(sun, 'Солнце описывает устойчивую линию самости')}; "
                    f"{_core_sentence(moon, 'Луна показывает эмоциональную потребность и способ восстановления')}. "
                    "Поэтому ядро лучше читать как живой механизм, а не как набор положений."
                ),
                (
                    f"{element_text} {modality_text} {house_text} "
                    f"{_core_sentence(_join_ru(mental_points), 'Мышление и действие добавляют к этой формуле свой темп')}. "
                    f"{aspect_text} В зрелом проявлении эта карта сильна там, где внутренний импульс получает форму: "
                    "сначала считывается ситуация, затем появляется ясная формулировка, и только после этого энергия "
                    "уходит в выбранное действие."
                ),
            ]
        )

    if section_id == "perception_and_mind":
        mercury = _placement_text(placements, "mercury")
        return "\n\n".join(
            [
                (
                    "Мышление здесь лучше описывать через способ собирать сигналы, а не через сухой список планет. "
                    f"{_sentence_or_default(mercury, 'Меркурий показывает, как человек формулирует, проверяет и удерживает мысль.')}"
                ),
                (
                    "Восприятие работает как фильтр: сначала нужно заметить оттенок ситуации, потом найти точные слова "
                    "и только после этого делать вывод. Из-за этого человек может казаться переменчивым снаружи, но "
                    "внутри он просто перепроверяет смысл, прежде чем закрепить позицию."
                ),
                (
                    "Сильная сторона такого ума — способность связывать детали в понятную картину. Риск появляется, "
                    "когда уточнение превращается в задержку: мысль уже достаточно ясна, но ей всё ещё хочется ещё одного "
                    "подтверждения."
                ),
            ]
        )

    if section_id == "emotional_regulation":
        moon = _placement_text(placements, "moon")
        return "\n\n".join(
            [
                (
                    "Эмоциональная регуляция показывает, как человек восстанавливает внутреннее равновесие после "
                    "напряжения. Это не про то, насколько он эмоционален внешне, а про то, где психика ищет безопасность. "
                    f"{_sentence_or_default(moon, 'Луна задаёт базовую эмоциональную потребность.')}"
                ),
                (
                    "Чувство здесь лучше обрабатывается, когда ему дают форму: назвать, отделить факт от тревоги, "
                    "понять, какая граница была задета. Если этого времени нет, реакция может уйти в защиту, паузу "
                    "или попытку всё рационализировать."
                ),
                (
                    "Зрелая стратегия — не подавлять сигнал, а распознавать его раньше. Тогда эмоциональная глубина "
                    "не превращается в хаос и не требует немедленного контроля над всем происходящим."
                ),
            ]
        )

    if section_id == "agency_and_desire":
        mars = _placement_text(placements, "mars")
        return "\n\n".join(
            [
                (
                    "Воля и действие описывают, как включается энергия выбора. Здесь важен не абстрактный напор, "
                    "а момент, когда человек внутренне признаёт: это моё направление, сюда стоит вкладываться. "
                    f"{_sentence_or_default(mars, 'Марс показывает стиль действия и сопротивления.')}"
                ),
                (
                    "Если цель чужая или задана давлением, энергия может рассыпаться. Если цель понятна и связана с "
                    "личным смыслом, появляется выносливость: можно возвращаться к задаче, поправлять детали и держать курс."
                ),
                (
                    "Зрелое действие здесь начинается с честного внутреннего да или нет. Чем раньше проговорены условия, "
                    "границы и цена решения, тем меньше саботажа и тем больше настоящей силы в движении."
                ),
            ]
        )

    if section_id == "relationships_and_intimacy":
        venus = _placement_text(placements, "venus")
        return "\n\n".join(
            [
                (
                    "Близость строится не только на симпатии, а на ощущении, что контакт выдерживает реальность. "
                    f"{_sentence_or_default(venus, 'Венера показывает язык привязанности, вкуса и выбора в отношениях.')}"
                ),
                (
                    "Человеку важно видеть, как другой обращается с границами, конфликтом и уязвимостью. Если слова "
                    "совпадают с действиями, доверие растёт. Если контакт требует угадывать или постоянно защищаться, "
                    "включается дистанция."
                ),
                (
                    "Зрелая форма отношений для такой карты — ясность без холодности. Договорённости, уважение к личному "
                    "пространству и честный разговор до накопления напряжения дают больше близости, чем драматичная интенсивность."
                ),
            ]
        )

    return "\n\n".join(
        [
            "Вектор роста показывает, во что может собраться карта, когда человек перестаёт жить только привычной защитой.",
            (
                "Главная задача — соединить устойчивость и движение: не ждать идеальной ясности, но и не бросаться "
                "в случайный импульс. Развитие начинается с права на черновик, проверку и постепенное уточнение формы."
            ),
            (
                "Зрелая версия этой карты появляется там, где человек сохраняет чувствительность, но не теряет опору; "
                "строит планы, но не превращает их в клетку; выбирает ответственность, но оставляет место живому смыслу."
            ),
        ]
    )


def _placements_from_themes(themes: list[Any]) -> dict[str, tuple[str, str]]:
    placements: dict[str, tuple[str, str]] = {}
    for theme in themes:
        for fact_key in getattr(theme, "fact_keys", ()):
            parts = str(fact_key).split(":")
            if len(parts) == 4 and parts[0] == "placement":
                placements[parts[1]] = (parts[2], parts[3].replace("house_", ""))
    return placements


def _aspects_from_themes(themes: list[Any]) -> list[tuple[str, str, str]]:
    aspects: list[tuple[str, str, str]] = []
    for theme in themes:
        for fact_key in getattr(theme, "fact_keys", ()):
            parts = str(fact_key).split(":")
            if len(parts) == 4 and parts[0] == "aspect":
                aspects.append((parts[1], parts[2], parts[3]))
    return aspects


def _balances_from_themes(themes: list[Any]) -> list[tuple[str, str, float]]:
    balances: list[tuple[str, str, float]] = []
    for theme in themes:
        for fact_key in getattr(theme, "fact_keys", ()):
            parts = str(fact_key).split(":")
            if len(parts) == 3 and parts[0] == "balance":
                balances.append((parts[1], parts[2], float(getattr(theme, "weight", 0.0))))
    return balances


def _placement_text(placements: dict[str, tuple[str, str]], body: str) -> str | None:
    placement = placements.get(body)
    if placement is None:
        return None
    sign, house = placement
    body_label = _BODY_LABELS.get(body, body)
    sign_label = _SIGN_LABELS.get(sign, sign)
    if body == "ascendant":
        return f"Асцендент в {sign_label} в {house} доме"
    if body == "mc":
        return f"MC в {sign_label} в {house} доме"
    return f"{body_label} в {sign_label} в {house} доме"


def _top_balance_keys(balances: list[tuple[str, str, float]], category: str, *, limit: int) -> list[str]:
    rows = [(key, value) for raw_category, key, value in balances if raw_category == category]
    return [key for key, _ in sorted(rows, key=lambda item: item[1], reverse=True)[:limit]]


def _aspect_sentence(aspects: list[tuple[str, str, str]]) -> str:
    if not aspects:
        return "Аспекты уточняют, где эта формула получает поддержку или напряжение."
    labels = [
        f"{_BODY_LABELS.get(left, left)} {_ASPECT_LABELS.get(aspect, aspect)} {_BODY_LABELS.get(right, right)}"
        for left, right, aspect in aspects[:3]
    ]
    return f"Ключевые связки: {_join_ru(labels)}; они показывают, где личная энергия получает поддержку или напряжение."


def _balance_sentence(keys: list[str], label: str) -> str:
    if not keys:
        return "Баланс карты добавляет к этому собственный темперамент."
    translated = [_BALANCE_LABELS.get(key, key) for key in keys]
    return f"В балансе заметна {label}: {_join_ru(translated)}."


def _house_sentence(houses: list[str]) -> str:
    if not houses:
        return "Акцент домов показывает, где эта энергия чаще всего становится видимой."
    labels = [f"{house} дом" for house in houses]
    return f"Сильнее всего тема проявляется через {_join_ru(labels)}."


def _core_sentence(value: str | None, default: str) -> str:
    return value or default


def _sentence_or_default(value: str | None, default: str) -> str:
    return f"{value}." if value else default


def _join_ru(items: list[str]) -> str:
    if not items:
        return ""
    if len(items) == 1:
        return items[0]
    return f"{', '.join(items[:-1])} и {items[-1]}"


_BODY_LABELS = {
    "ascendant": "Асцендент",
    "mc": "MC",
    "sun": "Солнце",
    "moon": "Луна",
    "mercury": "Меркурий",
    "venus": "Венера",
    "mars": "Марс",
    "jupiter": "Юпитер",
    "saturn": "Сатурн",
    "uranus": "Уран",
    "neptune": "Нептун",
    "pluto": "Плутон",
    "north_node": "Северный узел",
    "lilith": "Лилит",
}

_SIGN_LABELS = {
    "aries": "Овне",
    "taurus": "Тельце",
    "gemini": "Близнецах",
    "cancer": "Раке",
    "leo": "Льве",
    "virgo": "Деве",
    "libra": "Весах",
    "scorpio": "Скорпионе",
    "sagittarius": "Стрельце",
    "capricorn": "Козероге",
    "aquarius": "Водолее",
    "pisces": "Рыбах",
}

_ASPECT_LABELS = {
    "conjunction": "соединение",
    "opposition": "оппозиция",
    "trine": "трин",
    "square": "квадрат",
    "sextile": "секстиль",
    "quincunx": "квинконс",
}

_BALANCE_LABELS = {
    "fire": "огонь",
    "earth": "земля",
    "air": "воздух",
    "water": "вода",
    "cardinal": "кардинальность",
    "fixed": "фиксированность",
    "mutable": "мутабельность",
}


def _outline_contract_from_row(*, outline: models.ReportOutline, synthesis: NatalSynthesisV2) -> ReportOutlineV2:
    """Rebuild the typed outline contract used by section input builders."""

    return build_report_outline_v2(synthesis=synthesis, source_version=outline.source_version)


def _synthesis_contract(chart_id: uuid.UUID, synthesis_row: models.NatalSynthesis) -> NatalSynthesisV2:
    payload = synthesis_row.payload
    return NatalSynthesisV2(
        chart_id=chart_id,
        source_version=str(payload.get("source_version", _SOURCE_VERSION)),
        dominant_themes=tuple(_theme_from_payload(item) for item in payload.get("dominant_themes", [])),
        tensions=tuple(_theme_from_payload(item) for item in payload.get("tensions", [])),
        resources=tuple(_theme_from_payload(item) for item in payload.get("resources", [])),
        growth_vectors=tuple(_theme_from_payload(item) for item in payload.get("growth_vectors", [])),
        input_fact_keys=list(payload.get("input_fact_keys", [])),
    )


def _theme_from_payload(payload: dict[str, Any]) -> Any:
    from app.modules.astrotype_v2.synthesis import SynthesisThemeV2

    return SynthesisThemeV2(
        id=str(payload["id"]),
        title=str(payload["title"]),
        summary=str(payload["summary"]),
        primary_section=str(payload["primary_section"]),
        fact_keys=tuple(str(item) for item in payload.get("fact_keys", [])),
        evidence_ids=tuple(str(item) for item in payload.get("evidence_ids", [])),
        weight=float(payload.get("weight", 0.0)),
        confidence=float(payload.get("confidence", 0.0)),
        polarity=payload.get("polarity"),
        fact_type=payload.get("fact_type"),
    )


def _task_payload(
    *,
    generation_id: str,
    profile_id: uuid.UUID,
    report: models.NatalReport,
    status: str,
    force: bool,
) -> dict[str, Any]:
    return {
        "contract_version": "astrotype_v2_generation_task_v1",
        "generation_id": generation_id,
        "profile_id": str(profile_id),
        "report_id": str(report.id),
        "status": status,
        "report_status": report.status,
        "force": force,
    }


def _stable_hash(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
