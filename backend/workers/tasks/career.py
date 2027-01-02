"""Durable deterministic-first Career report generation task."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from time import perf_counter
from typing import Any, cast

import structlog
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, AsyncSession

from app.config import settings
from app.core.models import BaseModel
from app.infrastructure.celery_async import run_async_in_worker
from app.infrastructure.database import async_session_factory
from app.modules.astrotype_v2.models import NatalFact
from app.modules.career import expert_job, models
from app.modules.career.archetype_engine import build_archetype_rows, match_archetypes
from app.modules.career.business_events import emit_career_terminal
from app.modules.career.career_paths import build_career_path_rows, build_career_paths
from app.modules.career.dimension_engine import score_career_dimensions
from app.modules.career.dimension_persistence import build_dimension_rows
from app.modules.career.environment_engine import build_environment_rows, score_work_environment
from app.modules.career.interpretation_facts import (
    CareerInterpretationFacts,
    build_interpretation_fact_rows,
    build_interpretation_facts,
)
from app.modules.career.narrative import (
    CareerSegmentProvider,
    MockCareerSegmentProvider,
    StructuredCareerSegmentProviderAdapter,
    assemble_career_report_row,
    build_career_section_inputs,
    build_deterministic_career_report_row,
    run_career_segment_generation,
)
from app.modules.career.narrative_schemas import CareerSectionRenderInput
from app.modules.career.observability import bind_career_context, career_telemetry, safe_error_code
from app.modules.career.profile_resolver import build_resolution_row, resolve_career_profile
from app.modules.career.questionnaire import CareerQuestionnaireCompleted
from app.modules.career.repository import CareerRepository
from app.modules.career.role_matching import ROLE_CATALOG_VERSION, build_role_match_rows, match_roles
from app.modules.llm.provider import get_llm_provider
from workers.celery_app import app

logger = structlog.get_logger()
_CAREER_HARD_LIMIT_SECONDS = max(settings.LLM_TIMEOUT_SECONDS * 4 + 120, 720)
# Only these stages prove a worker claimed the job. A queued job may still
# arrive, even if the API has not yet persisted its broker receipt.
_WORKER_CLAIMED_STATUSES = ("calculating_dimensions", "deterministic_ready", "generating_sections")


def _generation_lock_params(generation_id: uuid.UUID) -> dict[str, str]:
    return {"name": f"career-generation:{generation_id}"}


@asynccontextmanager
async def _owned_generation_session(generation_id: uuid.UUID) -> AsyncIterator[AsyncSession]:
    async with async_session_factory() as session:
        engine = session.bind
        if not isinstance(engine, AsyncEngine):
            raise RuntimeError("Career generation requires an async PostgreSQL engine")
        # The same physical connection owns all commits; there is no open
        # transaction or row lock during the narrative provider request.
        async with engine.connect() as connection:
            params = _generation_lock_params(generation_id)
            try:
                await connection.execute(text("SELECT pg_advisory_lock(hashtextextended(:name, 0))"), params)
                await connection.commit()
                async with AsyncSession(bind=connection, expire_on_commit=False) as owned:
                    yield owned
                await connection.execute(text("SELECT pg_advisory_unlock(hashtextextended(:name, 0))"), params)
                await connection.commit()
            except BaseException:
                # Even a cancelled acquisition may have obtained the lock.
                await connection.invalidate()
                raise


async def _persist_parent_rows_before_children(
    *,
    repository: CareerRepository,
    parent_rows: Sequence[BaseModel],
    child_rows: Sequence[BaseModel],
) -> None:
    """Make FK parents visible to PostgreSQL before inserting child rows."""

    await repository.add_many(parent_rows)
    await repository.flush()
    await repository.add_many(child_rows)


_SECTION_RETRY_ERRORS = frozenset({"career_provider_failure", "career_validation_failure"})
SECTION_GENERATION_ATTEMPTS = 2


async def _generate_section(
    *,
    provider: CareerSegmentProvider,
    report: models.CareerReport,
    section_input: CareerSectionRenderInput,
) -> models.CareerSegmentGeneration:
    """Re-ask a section whose answer was unusable, because that verdict is per answer, not per section.

    A live model can slip a banned phrase or an uncited claim once and answer the very same section
    correctly on the next try, while the editorial gates stay strict. Only the final row is returned,
    so a rejected attempt never reaches the report.
    """

    row = await run_career_segment_generation(
        provider=provider,
        section_input=section_input,
        career_profile_id=report.career_profile_id,
        chart_id=report.chart_id,
        generation_id=report.generation_id,
    )
    attempts = 1
    while (
        attempts < SECTION_GENERATION_ATTEMPTS
        and getattr(row, "status", "ready") != "ready"
        and getattr(row, "error", None) in _SECTION_RETRY_ERRORS
    ):
        attempts += 1
        row = await run_career_segment_generation(
            provider=provider,
            section_input=section_input,
            career_profile_id=report.career_profile_id,
            chart_id=report.chart_id,
            generation_id=report.generation_id,
        )
    return row


async def _run_narrative_quality_pipeline(
    *,
    provider: CareerSegmentProvider,
    report: models.CareerReport,
    section_inputs: list[CareerSectionRenderInput],
) -> tuple[list[models.CareerSegmentGeneration], models.CareerReport]:
    """Run the claim-level section gates and final duplication assembly gate."""

    segment_rows = list(
        await asyncio.gather(
            *(
                _generate_section(provider=provider, report=report, section_input=section_input)
                for section_input in section_inputs
            )
        )
    )
    assembled = assemble_career_report_row(report=report, segment_rows=segment_rows)
    return segment_rows, assembled


async def _publish_career_checkpoint(
    db: AsyncSession,
    generation_id: uuid.UUID,
    *,
    skip_locked: bool = False,
    interrupted_before: datetime | None = None,
) -> tuple[models.CareerGeneration | None, bool]:
    generation = (
        await db.execute(
            select(models.CareerGeneration)
            .where(models.CareerGeneration.generation_id == generation_id)
            .with_for_update(skip_locked=skip_locked)
            .execution_options(populate_existing=True)
        )
    ).scalar_one_or_none()
    if generation is None:
        return generation, False
    if generation.diagnostics.get("expert"):
        if generation.status not in ("queued", "generating_sections"):
            return generation, False
        report = None
        try:
            needs_delivery = interrupted_before is not None and not expert_job.terminal(generation)
            if not needs_delivery:
                report = await expert_job.publish(db, generation)
        except (ValueError, TypeError):
            expert_job.reject_checkpoint(generation)
        else:
            if needs_delivery and interrupted_before is not None:
                if generation.updated_at >= interrupted_before:
                    return generation, False
                # The row and advisory lock serialize this wake with workers and other sweepers.
                task = generate_career_report.delay(generation_id=str(generation_id), section_keys=[])
                generation.celery_task_id = str(task.id)
                generation.updated_at = datetime.now(UTC)
                return generation, True
        await emit_career_terminal(db, generation, report=report)
        return generation, True
    candidate = generation.pending_publication
    if candidate is None:
        if (
            interrupted_before is None
            or generation.status not in _WORKER_CLAIMED_STATUSES
            or generation.updated_at >= interrupted_before
        ):
            return generation, False
        candidate = {
            "status": failure_status_for_generation(report_id=generation.report_id),
            "diagnostics": {"stage": "failed", "error": "career_worker_interrupted"},
        }
    status = candidate["status"]
    report = None
    if generation.report_id is not None:
        report = await CareerRepository(db).get_report_for_user(generation.report_id, generation.user_id)
        if report is None or (report.generation_id, report.career_profile_id, report.chart_id) != (
            generation_id,
            generation.career_profile_id,
            generation.chart_id,
        ):
            raise RuntimeError("Career publication checkpoint has no matching report")
        report.status = status
    if "segments" in candidate:
        if report is None:
            raise RuntimeError("Career publication has no report")
        report.narrative_payload = candidate["narrative_payload"]
        report.assembled_payload = candidate["assembled_payload"]
        db.add_all(
            models.CareerSegmentGeneration(
                career_profile_id=generation.career_profile_id,
                chart_id=generation.chart_id,
                generation_id=generation_id,
                **segment,
            )
            for segment in candidate["segments"]
        )
    generation.status = status
    generation.diagnostics = candidate["diagnostics"]
    generation.pending_publication = None
    await emit_career_terminal(db, generation, report=report)
    return generation, True


@app.task(name="career.reconcile_publications")  # type: ignore[untyped-decorator]
def reconcile_career_publications() -> int:
    return run_async_in_worker(_reconcile_career_publications())


async def _reconcile_career_publications() -> int:
    # Also allow a pre-fence worker's full hard limit during a rolling restart.
    before = datetime.now(UTC) - timedelta(
        seconds=max(settings.CAREER_STUCK_AFTER_MINUTES * 60, _CAREER_HARD_LIMIT_SECONDS + 60)
    )
    generation = models.CareerGeneration
    async with async_session_factory() as db:
        identifiers = (
            await db.scalars(
                select(generation.generation_id)
                .where(
                    (generation.pending_publication.is_not(None) & (generation.status != "queued"))
                    | (
                        (generation.status == "queued")
                        & generation.pending_publication.is_not(None)
                        & (generation.updated_at < before)
                    )
                    | (generation.status.in_(_WORKER_CLAIMED_STATUSES) & (generation.updated_at < before))
                )
                .order_by(generation.updated_at, generation.generation_id)
                .limit(50)
            )
        ).all()
    recovered = 0
    for generation_id in identifiers:
        async with async_session_factory() as db:
            try:
                if not await db.scalar(
                    text("SELECT pg_try_advisory_xact_lock(hashtextextended(:name, 0))"),
                    _generation_lock_params(generation_id),
                ):
                    continue
                # Recheck eligibility under both the delivery fence and the row lock.
                _, published = await _publish_career_checkpoint(
                    db, generation_id, skip_locked=True, interrupted_before=before
                )
                if published:
                    await db.commit()
                    recovered += 1
            except Exception:
                await db.rollback()
                logger.warning("career_publication_recovery_failed", generation_id=str(generation_id))
    return recovered


@app.task(  # type: ignore[untyped-decorator]
    name="career.generate_report",
    bind=True,
    max_retries=settings.LLM_MAX_RETRIES,
    default_retry_delay=30,
    soft_time_limit=max(settings.LLM_TIMEOUT_SECONDS * 4, 600),
    time_limit=_CAREER_HARD_LIMIT_SECONDS,
)
def generate_career_report(
    self: object,
    *,
    generation_id: str,
    section_keys: list[str] | None = None,
) -> dict[str, Any]:
    del self
    return run_async_in_worker(
        _generate_career_report_async(
            generation_id=uuid.UUID(generation_id),
            section_keys=section_keys or [],
        )
    )


@app.task(name="career.monitor_pipeline")  # type: ignore[untyped-decorator]
def monitor_career_pipeline() -> dict[str, Any]:
    return run_async_in_worker(_monitor_career_pipeline_async())


async def _monitor_career_pipeline_async() -> dict[str, Any]:
    now = datetime.now(UTC)
    stuck_cutoff = now - timedelta(minutes=settings.CAREER_STUCK_AFTER_MINUTES)
    validator_cutoff = now - timedelta(minutes=settings.CAREER_MONITOR_WINDOW_MINUTES)
    active_stage_by_status = {
        "queued": "deterministic",
        "calculating_dimensions": "deterministic",
        "deterministic_ready": "narrative",
        "generating_sections": "narrative",
    }
    async with async_session_factory() as db:
        stuck_result = await db.execute(
            select(models.CareerGeneration.status, func.count())
            .where(
                models.CareerGeneration.status.in_(tuple(active_stage_by_status)),
                models.CareerGeneration.updated_at < stuck_cutoff,
            )
            .group_by(models.CareerGeneration.status)
        )
        stuck_by_stage = {"deterministic": 0, "narrative": 0}
        for status_name, count in stuck_result.all():
            stuck_by_stage[active_stage_by_status[str(status_name)]] += int(count)
        validator_result = await db.execute(
            select(func.count())
            .select_from(models.CareerSegmentGeneration)
            .where(
                models.CareerSegmentGeneration.error == "career_validation_failure",
                models.CareerSegmentGeneration.updated_at >= validator_cutoff,
            )
        )
        validator_failures = int(validator_result.scalar_one())

    for stage_name, count in stuck_by_stage.items():
        if count:
            career_telemetry.record(
                stage=stage_name,
                outcome="stuck",
                operation="scan",
                error_code="career_stuck_generation",
                amount=count,
            )
    alerts = build_career_monitor_alerts(
        stuck_by_stage=stuck_by_stage,
        validator_failures=validator_failures,
        validator_failure_threshold=settings.CAREER_VALIDATOR_ALERT_THRESHOLD,
    )
    for alert in alerts:
        logger.warning("career_pipeline_alert", alert=alert)
    return {
        "stuck_by_stage": stuck_by_stage,
        "validator_failures": validator_failures,
        "alerts": list(alerts),
    }


async def _generate_career_report_async(
    *,
    generation_id: uuid.UUID,
    section_keys: list[str],
) -> dict[str, Any]:
    async with _owned_generation_session(generation_id) as db:
        repository = CareerRepository(db)
        pinned = await db.scalar(select(models.CareerGeneration).filter_by(generation_id=generation_id))
        if (
            pinned is not None
            and pinned.diagnostics.get("expert")
            and pinned.status in ("queued", "generating_sections")
        ):
            await db.refresh(pinned, with_for_update=True)
            if pinned.status in ("queued", "generating_sections"):
                try:
                    await expert_job.advance(db, pinned)
                except (ValueError, TypeError):
                    expert_job.reject_checkpoint(pinned)
                    await emit_career_terminal(db, pinned)
                else:
                    await _publish_career_checkpoint(db, generation_id)
                await db.commit()
                return {
                    "generation_id": str(generation_id),
                    "report_id": str(pinned.report_id) if pinned.report_id else None,
                    "status": pinned.status,
                }
        generation = await repository.claim_generation(generation_id)
        if generation is None:
            existing, _ = await _publish_career_checkpoint(db, generation_id)
            if existing is None:
                raise ValueError("Career generation not found")
            result = {
                "generation_id": str(existing.generation_id),
                "report_id": str(existing.report_id) if existing.report_id is not None else None,
                "status": existing.status,
                "duplicate_delivery": True,
            }
            await db.commit()
            return result
        await db.commit()
        stage = "deterministic"
        stage_started = perf_counter()
        event_logger = bind_career_context(
            generation_id=str(generation.generation_id),
            report_id=str(generation.report_id) if generation.report_id else None,
            user_id=str(generation.user_id),
        )
        publishing_result = False
        try:
            event_logger.info("career_generation_started", operation=generation.operation)
            if generation.operation == "regenerate":
                if generation.source_report_id is None:
                    raise ValueError("Regeneration source report is missing")
                source = await repository.get_report_for_user(generation.source_report_id, generation.user_id)
                if source is None:
                    raise ValueError("Regeneration source report not found")
                report = build_regeneration_report_row(
                    source=source,
                    generation_id=generation.generation_id,
                    idempotency_key=generation.idempotency_key,
                    version=await repository.allocate_report_version(generation.career_profile_id),
                )
                facts = CareerInterpretationFacts.model_validate(report.deterministic_payload)
            else:
                profile = await repository.get_profile_for_user(generation.career_profile_id, generation.user_id)
                if profile is None:
                    raise ValueError("Career profile not found")
                questionnaire = await repository.get_questionnaire_session(
                    career_profile_id=profile.id,
                    questionnaire_version=profile.questionnaire_version,
                )
                if questionnaire is None or questionnaire.status != "completed":
                    raise ValueError("Questionnaire is not completed")
                answer_rows = await repository.list_questionnaire_answers(questionnaire.id)
                answers = CareerQuestionnaireCompleted.model_validate(
                    {row.question_key: row.answer.get("value") for row in answer_rows}
                )
                natal_facts_result = await db.execute(
                    select(NatalFact).where(NatalFact.chart_id == profile.chart_id).order_by(NatalFact.fact_key)
                )
                natal_facts = list(natal_facts_result.scalars().all())
                if not natal_facts:
                    raise ValueError("Persisted v2 natal facts are missing")
                dimensions = list(score_career_dimensions(natal_facts))
                resolution = resolve_career_profile(dimensions=dimensions, answers=answers)
                archetypes = match_archetypes(dimensions=dimensions, resolution=resolution)
                environment = score_work_environment(dimensions=dimensions, resolution=resolution)
                role_matches = match_roles(
                    dimensions=dimensions,
                    environment=environment,
                    resolution=resolution,
                )
                career_paths = build_career_paths(matches=role_matches, resolution=resolution)
                facts = build_interpretation_facts(
                    profile_id=profile.id,
                    chart_id=profile.chart_id,
                    dimensions=dimensions,
                    archetypes=archetypes,
                    environment=environment,
                    resolution=resolution,
                    role_matches=role_matches,
                    career_paths=career_paths,
                    questionnaire_evidence={row.question_key: row.id for row in answer_rows if row.id is not None},
                    questionnaire_context={
                        "current_activity": answers.current_activity,
                        "change_goal": answers.change_goal,
                        "current_constraints": answers.current_constraints,
                    },
                )
                report = build_deterministic_career_report_row(
                    facts=facts,
                    generation_id=generation.generation_id,
                    idempotency_key=generation.idempotency_key,
                    version=await repository.allocate_report_version(profile.id),
                    questionnaire_version=questionnaire.questionnaire_version,
                )
                dimension_rows, evidence_rows = build_dimension_rows(
                    career_profile_id=profile.id,
                    chart_id=profile.chart_id,
                    generation_id=generation.generation_id,
                    results=dimensions,
                )
                archetype_rows = build_archetype_rows(
                    career_profile_id=profile.id,
                    chart_id=profile.chart_id,
                    generation_id=generation.generation_id,
                    results=archetypes,
                )
                environment_rows = build_environment_rows(
                    career_profile_id=profile.id,
                    chart_id=profile.chart_id,
                    generation_id=generation.generation_id,
                    result=environment,
                )
                role_rows = build_role_match_rows(
                    career_profile_id=profile.id,
                    chart_id=profile.chart_id,
                    generation_id=generation.generation_id,
                    matches=role_matches,
                )
                path_rows = build_career_path_rows(
                    career_profile_id=profile.id,
                    chart_id=profile.chart_id,
                    role_rows=role_rows,
                    paths=career_paths,
                )
                await _persist_parent_rows_before_children(
                    repository=repository,
                    parent_rows=[*dimension_rows, *role_rows],
                    child_rows=[
                        *evidence_rows,
                        build_resolution_row(
                            career_profile_id=profile.id,
                            chart_id=profile.chart_id,
                            generation_id=generation.generation_id,
                            resolution=resolution,
                        ),
                        *archetype_rows,
                        *environment_rows,
                        *path_rows,
                        *build_interpretation_fact_rows(facts, generation_id=generation.generation_id),
                    ],
                )

            await repository.add(report)
            await repository.flush()
            generation.report_id = report.id
            generation.status = "deterministic_ready"
            generation.diagnostics = {"stage": "deterministic_ready"}
            await db.commit()
            career_telemetry.record(
                stage="deterministic",
                outcome="ready",
                duration_seconds=perf_counter() - stage_started,
                operation=generation.operation,
            )
            career_telemetry.record(
                stage="deterministic",
                outcome="version_observed",
                operation=generation.operation,
                scoring_version=report.scoring_version,
                catalog_version=ROLE_CATALOG_VERSION,
            )
            if generation.operation == "regenerate":
                career_telemetry.record(stage="narrative", outcome="retried", operation="regenerate")
            stage = "narrative"
            stage_started = perf_counter()

            inputs = build_career_section_inputs(facts)
            if section_keys:
                requested = set(section_keys)
                unknown = requested - {item.section_key for item in inputs}
                if unknown:
                    raise ValueError(f"Unknown Career section keys: {sorted(unknown)}")
                inputs = [item for item in inputs if item.section_key in requested]
            generation.status = "generating_sections"
            generation.diagnostics = {"stage": "narrative", "section_keys": [item.section_key for item in inputs]}
            await db.commit()

            provider = _career_provider()
            segment_rows, assembled = await _run_narrative_quality_pipeline(
                provider=provider,
                report=report,
                section_inputs=inputs,
            )
            publishing_result = True
            generation.pending_publication = {
                "status": assembled.status,
                "diagnostics": {"stage": "complete", "report_status": assembled.status},
                "narrative_payload": assembled.narrative_payload,
                "assembled_payload": assembled.assembled_payload,
                "segments": [
                    {
                        "section_key": s.section_key,
                        "status": s.status,
                        "prompt_version": s.prompt_version,
                        "provider": s.provider,
                        "model_version": s.model_version,
                        "input_payload": s.input_payload,
                        "output_payload": s.output_payload,
                        "error": s.error,
                    }
                    for s in segment_rows
                ],
            }
            await db.commit()
            await _publish_career_checkpoint(db, generation_id)
            await db.commit()
            for segment in segment_rows:
                career_telemetry.record(
                    stage="narrative",
                    outcome="ready" if segment.status == "ready" else "failed",
                    operation=generation.operation,
                    section_key=segment.section_key,
                )
            career_telemetry.record(
                stage="narrative",
                outcome="ready" if assembled.status == "ready" else "partial_failure",
                duration_seconds=perf_counter() - stage_started,
                operation=generation.operation,
            )
            event_logger.info(
                "career_generation_completed",
                report_id=str(report.id),
                status=generation.status,
                scoring_version=report.scoring_version,
                prompt_version=report.prompt_version,
                model_version=settings.LLM_MODEL,
            )
            return {
                "generation_id": str(generation.generation_id),
                "report_id": str(report.id),
                "status": generation.status,
            }
        except Exception as exc:
            if isinstance(db.bind, AsyncConnection) and db.bind.invalidated:
                raise  # A reconnect would no longer own this generation.
            await db.rollback()
            if publishing_result:
                # An outbox/commit error is not a narrative failure. Also never
                # replace an already committed result if post-commit telemetry fails.
                raise
            generation = await _load_generation(db, generation_id)
            if generation is not None:
                generation.pending_publication = {
                    "status": failure_status_for_generation(report_id=generation.report_id),
                    "diagnostics": {"stage": "failed", "error": type(exc).__name__},
                }
                await db.commit()
                await _publish_career_checkpoint(db, generation_id)
                await db.commit()
                career_telemetry.record(
                    stage=stage,
                    outcome="failed",
                    duration_seconds=perf_counter() - stage_started,
                    operation=generation.operation,
                    error_code=safe_error_code(exc, stage=stage),
                )
            logger.exception("career_generation_failed", generation_id=str(generation_id))
            raise


async def _load_generation(
    db: AsyncSession,
    generation_id: uuid.UUID,
) -> models.CareerGeneration | None:
    result = await db.execute(
        select(models.CareerGeneration).where(models.CareerGeneration.generation_id == generation_id)
    )
    return result.scalar_one_or_none()


def failure_status_for_generation(*, report_id: uuid.UUID | None) -> str:
    """Keep committed deterministic artifacts readable after narrative failure."""

    return "narrative_failed" if report_id is not None else "failed"


def build_career_monitor_alerts(
    *,
    stuck_by_stage: dict[str, int],
    validator_failures: int,
    validator_failure_threshold: int,
) -> tuple[str, ...]:
    alerts = [
        f"career_stuck_generation:{stage}:{stuck_by_stage[stage]}"
        for stage in ("deterministic", "narrative")
        if stuck_by_stage.get(stage, 0) > 0
    ]
    if validator_failures >= validator_failure_threshold:
        alerts.append(f"career_validator_failure_spike:{validator_failures}")
    return tuple(alerts)


def build_regeneration_report_row(
    *,
    source: models.CareerReport,
    generation_id: uuid.UUID,
    idempotency_key: str,
    version: int,
) -> models.CareerReport:
    """Create a new narrative attempt without mutating deterministic artifacts."""

    return models.CareerReport(
        career_profile_id=source.career_profile_id,
        chart_id=source.chart_id,
        generation_id=generation_id,
        idempotency_key=idempotency_key,
        version=version,
        status="deterministic_ready",
        scoring_version=source.scoring_version,
        reference_version=source.reference_version,
        questionnaire_version=source.questionnaire_version,
        prompt_version=source.prompt_version,
        deterministic_payload=dict(source.deterministic_payload),
        narrative_payload={"sections": [], "section_order": source.narrative_payload.get("section_order", [])},
        assembled_payload={
            **source.assembled_payload,
            "status": "deterministic_ready",
            "regenerated_from": str(source.id),
        },
    )


def _career_provider() -> Any:
    if settings.LLM_PROVIDER == "mock":
        return MockCareerSegmentProvider()
    provider = get_llm_provider()
    return StructuredCareerSegmentProviderAdapter(
        provider=cast(Any, provider),
        provider_name=settings.LLM_PROVIDER,
        model_name=settings.LLM_MODEL,
    )
