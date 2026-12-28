"""Astrotype v2 report API endpoints."""

from __future__ import annotations

import asyncio
from collections import OrderedDict
from typing import Annotated, Any, Literal
from uuid import UUID, uuid4

from fastapi import APIRouter, Body, Depends, Header, HTTPException, status
from fastapi.responses import JSONResponse, Response
from pydantic import BaseModel, StrictBool, ValidatorFunctionWrapHandler, WrapValidator
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.dependencies import get_current_user, get_db
from app.modules.analytics.schemas import BusinessEventInput, EventType, Product
from app.modules.analytics.service import emit_business_event
from app.modules.astrotype_v2 import models, self_cutover
from app.modules.astrotype_v2.access import BASIC_REPORT_TYPE, report_access_operation
from app.modules.astrotype_v2.api_runtime import (
    EnqueuedGenerationResponse,
    build_generation_accepted_response,
    build_generation_status_payload,
    build_report_progress_v2,
    build_report_read_payload_v2,
    public_reader_copy,
    public_segment_payload,
)
from app.modules.astrotype_v2.business_events import emit_self_generation_failure
from app.modules.astrotype_v2.fact_view import build_fact_evidence_payload
from app.modules.astrotype_v2.infographic_data import build_infographic_api_payload_v2
from app.modules.astrotype_v2.pdf import generate_self_pdf, generate_v2_report_pdf
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.segment_errors import public_error_code
from app.modules.astrotype_v2.self_admission import open_self, reader_navigation
from app.modules.astrotype_v2.self_reader import accept_retry, self_response
from app.modules.authorization.report_access import ReportAccessPolicy
from app.modules.authorization.service import EntitlementsService
from app.modules.profiles.models import PersonProfile
from app.modules.users.models import User

router = APIRouter(prefix="/astrotype-v2", tags=["astrotype-v2"])


class GenerateV2ReportRequest(BaseModel):
    model_config = {"extra": "forbid"}
    profile_id: UUID
    request_id: UUID | None = None
    upgrade: StrictBool = False
    narrative_version: Literal["self_v2"] | None = None
    force: bool = False


class RegenerateV2ReportRequest(BaseModel):
    model_config = {"extra": "forbid"}
    request_id: UUID | None = None
    upgrade: StrictBool = False
    narrative_version: Literal["self_v2"] | None = None
    force: bool = True


class RetrySelfV3Request(BaseModel):
    model_config = {"extra": "forbid"}
    scope: Literal["failed_only"]
    generation_id: UUID


def _validate_command(value: object, handler: ValidatorFunctionWrapHandler) -> object:
    # FastAPI's default validation response includes the submitted input.
    try:
        return handler(value)
    except ValueError:
        raise HTTPException(422, "Invalid report command") from None


@router.post("/reports", status_code=status.HTTP_202_ACCEPTED)
@report_access_operation("create")
async def generate_v2_report(
    body: GenerateV2ReportRequest,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UUID, Depends(get_current_user)],
) -> JSONResponse:
    """Open an owned Self report or admit a command under the current write barrier."""

    repository = AstrotypeV2Repository(db)
    await _lock_report_owner(db, current_user, retry=True)
    if not await repository.profile_is_owned(profile_id=body.profile_id, user_id=current_user):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Profile not found")
    await _require_basic_report_access(db=db, user_id=current_user)
    mode = await self_cutover.self_mode(db)
    if body.narrative_version:
        raise HTTPException(409, "generation_retired")
    if mode != "legacy":
        return await open_self(
            repository,
            current_user,
            body.profile_id,
            mode=mode,
            request_id=body.request_id,
            force=body.force,
            upgrade=body.upgrade,
        )
    if body.upgrade:
        raise HTTPException(409, "Upgrade not available")
    latest_report = await repository.get_latest_report_for_profile(profile_id=body.profile_id, user_id=current_user)
    if latest_report is not None and not body.force:
        return JSONResponse(
            status_code=status.HTTP_200_OK,
            content={
                "contract_version": "astrotype_v2_generation_job_v1",
                "status": "already_exists",
                "profile_id": str(body.profile_id),
                "report_id": str(latest_report.id),
                "links": {"report": f"/api/v1/astrotype-v2/reports/{latest_report.id}"},
            },
        )

    from workers.tasks.astrotype_v2 import generate_natal_report_v2

    response = await _enqueue_persisted_v2_generation(
        repository=repository,
        db=db,
        profile_id=body.profile_id,
        user_id=current_user,
        queue=generate_natal_report_v2,
        force=body.force,
    )
    return JSONResponse(status_code=response.status_code, content=response.payload)


async def _self_read(
    db: AsyncSession, uid: UUID, rid: UUID, view: Literal["generation", "detail", "progress"]
) -> dict[str, Any]:
    payload = await self_response(db, uid, rid, view)
    progress = payload.get("progress", payload)
    if progress["can_retry"] and await self_cutover.self_mode(db) not in {"legacy", "v3_only"}:
        progress["can_retry"] = False
    return payload


@router.get("/reports/generations/{generation_id}")
@report_access_operation("status")
async def get_v2_generation_status(
    generation_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UUID, Depends(get_current_user)],
) -> dict[str, Any]:
    """Return persisted status for an accepted generation id."""

    await _lock_report_owner(db, current_user)
    edition_id = await _owned_generation_edition(db=db, generation_id=generation_id, current_user=current_user)
    await _require_basic_report_access(db=db, user_id=current_user)
    repository = AstrotypeV2Repository(db)
    if edition_id is not None:
        return await _self_read(db, current_user, edition_id, "generation")
    generation = await repository.get_generation_for_user(generation_id=generation_id, user_id=current_user)
    if generation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Generation not found")
    if generation.report_id is None:
        report = await repository.get_report_for_generation(
            generation_id=generation_id, user_id=current_user, profile_id=generation.profile_id
        )
    else:
        report = await repository.get_report_for_user(
            report_id=generation.report_id, user_id=current_user, profile_id=generation.profile_id
        )
    outline = await repository.get_outline_for_chart(report.chart_id) if report is not None else None
    segments = await repository.list_segments_for_outline(outline.id) if outline is not None else []
    return build_generation_status_payload(generation=generation, report=report, outline=outline, segments=segments)


@router.get("/reports/{report_id}")
@report_access_operation("read")
async def get_v2_report(
    report_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UUID, Depends(get_current_user)],
) -> dict[str, Any]:
    """Return the full v2 report payload for its owner."""

    repository = AstrotypeV2Repository(db)
    report = await _authorized_report(
        repository=repository,
        db=db,
        report_id=report_id,
        user_id=current_user,
    )
    navigation = await reader_navigation(repository, current_user, report_id, await self_cutover.self_mode(db))
    if report is None:
        return {**await _self_read(db, current_user, report_id, "detail"), **navigation}
    outline = await repository.get_outline_for_chart(report.chart_id)
    chart = await repository.get_chart(report.chart_id)
    profile = await _load_profile(db=db, chart=chart, user_id=current_user)
    infographic = await repository.get_infographic_data_for_chart(report.chart_id)
    facts = await repository.list_facts_for_chart(report.chart_id)
    evidence = [row for fact in facts for row in await repository.list_fact_evidence(fact.id)]
    segments = await repository.list_segments_for_outline(outline.id) if outline is not None else []
    payload = build_report_read_payload_v2(
        report=report,
        outline=outline,
        infographic=infographic,
        facts=build_fact_evidence_payload(facts=facts, evidence=evidence),
        segments=segments,
        profile=profile,
    )
    return {**payload, **navigation}


# Only final, immutable publications. Never look up bytes before the current
# access check and the reader's consistency check. No persistent or HTTP cache.
_PdfKey = tuple[UUID, UUID, str, str]
_pdf_cache: OrderedDict[_PdfKey, tuple[object, bytes]] = OrderedDict()


def _published_pdf(owner: UUID, report_id: UUID, edition: dict[str, Any]) -> bytes:
    key = (owner, report_id, "self-v3-print-1", "ru")
    cached = _pdf_cache.get(key)
    if cached is not None:
        return cached[1]
    data = generate_self_pdf(edition)
    token = object()

    def expire() -> None:
        entry = _pdf_cache.get(key)
        if entry and entry[0] is token:
            del _pdf_cache[key]

    if len(_pdf_cache) >= 16:
        _pdf_cache.popitem(last=False)
    _pdf_cache[key] = (token, data)
    asyncio.get_running_loop().call_later(60, expire)
    return data


@router.get("/reports/{report_id}/pdf")
@report_access_operation("export")
async def get_v2_report_pdf(
    report_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UUID, Depends(get_current_user)],
) -> Response:
    """Export only the authorized edition named by the URL."""

    repository = AstrotypeV2Repository(db)
    report = await _authorized_report(repository=repository, db=db, report_id=report_id, user_id=current_user)
    if report is None:
        # Reject unpublished candidates without loading their plans or prose.
        publication_id = await db.scalar(
            select(models.SelfPublicationV3.id).filter_by(edition_id=report_id, user_id=current_user)
        )
        if publication_id is None:
            raise HTTPException(409, "Report operation not available")
        detail = await self_response(db, current_user, report_id, "detail")
        edition = detail["report"]
        if edition["status"] != "complete" or edition["narrative_version"] != "self_v3":
            raise HTTPException(409, "Report operation not available")
        pdf_bytes = _published_pdf(current_user, report_id, edition)
        filename = f"astrotype-self-{report_id}.pdf"
    else:
        chart = await repository.get_chart(report.chart_id)
        profile = await _load_profile(db=db, chart=chart, user_id=current_user)
        pdf_bytes = generate_v2_report_pdf(
            report_payload={
                "deterministic_payload": public_reader_copy(report.deterministic_payload),
                "narrative_payload": public_reader_copy(report.narrative_payload),
                "assembled_payload": public_reader_copy(report.assembled_payload),
            },
            profile_name=profile.name if profile is not None else "",
        )
        filename = f"astrotype-v2-report-{report.id}.pdf"
    return Response(
        content=pdf_bytes,
        media_type="application/pdf",
        headers={"Content-Disposition": f'attachment; filename="{filename}"', "Cache-Control": "private, no-store"},
    )


@router.get("/reports/{report_id}/progress")
@report_access_operation("status")
async def get_v2_report_progress(
    report_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UUID, Depends(get_current_user)],
) -> dict[str, Any]:
    """Return segment-level generation progress for polling clients."""

    repository = AstrotypeV2Repository(db)
    report = await _authorized_report(
        repository=repository,
        db=db,
        report_id=report_id,
        user_id=current_user,
    )
    if report is None:
        return await _self_read(db, current_user, report_id, "progress")
    outline = await repository.get_outline_for_chart(report.chart_id)
    segments = await repository.list_segments_for_outline(outline.id) if outline is not None else []
    return build_report_progress_v2(report=report, outline=outline, segments=segments)


@router.get("/reports/{report_id}/facts")
@report_access_operation("calculation")
async def get_v2_report_facts(
    report_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UUID, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """Return deterministic v2 facts and evidence for a report."""

    repository = AstrotypeV2Repository(db)
    report = await _load_basic_report_for_user(
        repository=repository,
        db=db,
        report_id=report_id,
        user_id=current_user,
    )
    facts = await repository.list_facts_for_chart(report.chart_id)
    evidence = [row for fact in facts for row in await repository.list_fact_evidence(fact.id)]
    return public_reader_copy(build_fact_evidence_payload(facts=facts, evidence=evidence))


@router.get("/reports/{report_id}/infographic")
@report_access_operation("calculation")
async def get_v2_report_infographic(
    report_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UUID, Depends(get_current_user)],
) -> dict[str, Any]:
    """Return reusable deterministic infographic payload for a report."""

    repository = AstrotypeV2Repository(db)
    report = await _load_basic_report_for_user(
        repository=repository,
        db=db,
        report_id=report_id,
        user_id=current_user,
    )
    infographic = await repository.get_infographic_data_for_chart(report.chart_id)
    if infographic is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Infographic data is not ready")
    facts = await repository.list_facts_for_chart(report.chart_id)
    evidence = [row for fact in facts for row in await repository.list_fact_evidence(fact.id)]
    return build_infographic_api_payload_v2(
        chart_id=report.chart_id,
        source_version=infographic.source_version,
        calculation_layer=public_reader_copy(infographic.calculation_layer),
        evidence_cards=public_reader_copy(build_fact_evidence_payload(facts=facts, evidence=evidence)),
    )


@router.get("/reports/{report_id}/segments")
@report_access_operation("segments")
async def get_v2_report_segments(
    report_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UUID, Depends(get_current_user)],
) -> list[dict[str, Any]]:
    """Return segment generation artifacts for a report."""

    repository = AstrotypeV2Repository(db)
    report = await _load_basic_report_for_user(
        repository=repository,
        db=db,
        report_id=report_id,
        user_id=current_user,
    )
    outline = await repository.get_outline_for_chart(report.chart_id)
    if outline is None:
        return []
    segments = await repository.list_segments_for_outline(outline.id)
    return [
        {
            "section_key": row.section_key,
            "status": row.status,
            "payload": public_segment_payload(row),
            "error": public_error_code(row.status, row.error),
        }
        for row in segments
    ]


@router.post("/reports/{report_id}/regenerate", status_code=status.HTTP_202_ACCEPTED)
@report_access_operation("regenerate")
async def regenerate_v2_report(
    report_id: UUID,
    db: Annotated[AsyncSession, Depends(get_db)],
    current_user: Annotated[UUID, Depends(get_current_user)],
    body: Annotated[
        RegenerateV2ReportRequest | RetrySelfV3Request | None, Body(), WrapValidator(_validate_command)
    ] = None,
    idempotency_key: Annotated[str | None, Header(alias="Idempotency-Key")] = None,
) -> JSONResponse:
    """Keep legacy regeneration distinct from continuation of one frozen edition."""

    retry = body if isinstance(body, RetrySelfV3Request) else None
    repository = AstrotypeV2Repository(db)
    report = await _authorized_report(
        repository=repository,
        retry=retry,
        write=True,
        db=db,
        report_id=report_id,
        user_id=current_user,
    )
    mode = await self_cutover.self_mode(db)
    if isinstance(body, RegenerateV2ReportRequest) and body.narrative_version:
        raise HTTPException(409, "generation_retired")
    if isinstance(body, RegenerateV2ReportRequest) and body.upgrade:
        if mode == "legacy":
            raise HTTPException(409, "Upgrade not available")
        pid = await repository.self_report_profile(current_user, report_id)
        return await open_self(
            repository,
            current_user,
            pid,
            mode=mode,
            request_id=body.request_id,
            force=body.force,
            upgrade=True,
            target=report_id,
        )
    if report is None:
        if mode not in {"legacy", "v3_only"}:
            raise HTTPException(503, "generation_paused")
        if not retry or not idempotency_key:
            raise HTTPException(409, "Retry not available")
        try:
            key = UUID(idempotency_key)
        except ValueError:
            raise HTTPException(422, "Invalid idempotency key") from None
        receipt = await accept_retry(db, current_user, report_id, retry.generation_id, key)
        return JSONResponse(status_code=202, content=receipt)
    if mode != "legacy":
        raise HTTPException(409, "new_edition_required")
    chart = await repository.get_chart(report.chart_id)
    if chart is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Chart is not available")

    from workers.tasks.astrotype_v2 import generate_natal_report_v2

    response = await _enqueue_persisted_v2_generation(
        repository=repository,
        db=db,
        profile_id=chart.profile_id,
        user_id=current_user,
        queue=generate_natal_report_v2,
        force=(body.force if isinstance(body, RegenerateV2ReportRequest) else True),
    )
    payload = {**response.payload, "previous_report_id": str(report.id)}
    return JSONResponse(status_code=response.status_code, content=payload)


async def _enqueue_persisted_v2_generation(
    *,
    repository: AstrotypeV2Repository,
    db: AsyncSession,
    profile_id: UUID,
    user_id: UUID,
    queue: Any,
    force: bool,
) -> EnqueuedGenerationResponse:
    generation_id = uuid4()
    generation = models.NatalReportGeneration(
        generation_id=generation_id,
        user_id=user_id,
        profile_id=profile_id,
        status="queued",
        diagnostics={"force": force},
    )
    await repository.add(generation)
    await repository.flush()
    if settings.BUSINESS_MONITORING_ENABLED:
        await emit_business_event(
            db,
            BusinessEventInput(
                event_type=EventType.REPORT_REQUESTED,
                entity_id=generation_id,
                subject_id=user_id,
                product=Product.SELF,
                occurred_at=generation.created_at,
            ),
        )
    await db.commit()

    async def recheck_access() -> None:
        await _lock_report_owner(db, user_id)
        if not await repository.profile_is_owned(profile_id=profile_id, user_id=user_id):
            raise HTTPException(404, "Profile not found")
        await _require_basic_report_access(db=db, user_id=user_id)

    published = False
    publish_error = None
    try:
        async with db.begin():
            await recheck_access()
            if await self_cutover.self_mode(db) != "legacy":
                raise HTTPException(503, "generation_paused")
            try:
                task = queue.delay(
                    profile_id=str(profile_id),
                    user_id=str(user_id),
                    generation_id=str(generation_id),
                    force=force,
                )
                published = True
            except Exception as exc:
                publish_error = exc

        # Dispatch released the locks. Reauthorize before loading diagnostics
        # even if the broker outcome was ambiguous and the worker may have won.
        async with db.begin():
            await recheck_access()
            if await self_cutover.self_mode(db) != "legacy":
                raise HTTPException(503, "generation_paused")
            await db.refresh(generation, with_for_update=True)
            abandoned = publish_error is not None and generation.status == "queued"
            if abandoned:
                generation.status = "failed"
                generation.diagnostics = {"force": force, "error_code": "self_queue_unavailable"}
                await emit_self_generation_failure(db, generation)
            elif generation.status == "queued":
                generation.celery_task_id = str(getattr(task, "id", "")) or None
    except HTTPException:
        if published:
            # The worker owns a successfully published job, even after revocation.
            raise
        # Do not reload diagnostics after revocation, or leave undispatched work queued.
        job = models.NatalReportGeneration
        async with db.begin():
            if await self_cutover.self_mode(db) != "legacy":
                # The cutover also freezes historical diagnostics. Never overwrite the barrier.
                raise
            failed = await db.scalar(
                update(job)
                .where(job.generation_id == generation_id, job.status == "queued")
                .values(status="failed", diagnostics={"force": force, "error_code": "access_revoked"})
                .returning(job.id)
            )
            if failed is not None:
                await emit_self_generation_failure(db, generation)
        raise
    if abandoned:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE, detail="Self queue unavailable"
        ) from publish_error
    payload = build_generation_accepted_response(
        profile_id=profile_id,
        user_id=user_id,
        generation_id=generation_id,
        force=force,
    )
    payload["celery_task_id"] = generation.celery_task_id
    return EnqueuedGenerationResponse(payload=payload)


async def _owned_generation_edition(*, db: AsyncSession, generation_id: UUID, current_user: UUID) -> UUID | None:
    """Return the V3 edition ID, or None for an owned legacy job. Never load diagnostics."""
    job = models.NatalReportGeneration
    owned = await db.scalar(
        select(job.generation_id)
        .join(PersonProfile, PersonProfile.id == job.profile_id)
        .where(job.generation_id == generation_id, job.user_id == current_user, PersonProfile.user_id == current_user)
        .where(
            job.report_id.is_(None)
            | select(models.NatalReport.id)
            .join(models.NatalChart, models.NatalChart.id == models.NatalReport.chart_id)
            .where(
                models.NatalReport.id == job.report_id,
                models.NatalChart.user_id == current_user,
                models.NatalChart.profile_id == job.profile_id,
            )
            .exists()
        )
        .with_for_update(read=True)
    )
    if owned is not None:
        return None
    candidate = models.SelfJobV3
    edition_id = await db.scalar(
        select(candidate.edition_id)
        .join(PersonProfile, PersonProfile.id == candidate.profile_id)
        .where(candidate.id == generation_id, candidate.user_id == current_user, PersonProfile.user_id == current_user)
        .with_for_update(read=True)
    )
    if edition_id is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Generation not found")
    return edition_id


async def _load_basic_report_for_user(
    *,
    repository: AstrotypeV2Repository,
    db: AsyncSession,
    report_id: UUID,
    user_id: UUID,
) -> models.NatalReport:
    report = await _authorized_report(repository=repository, db=db, report_id=report_id, user_id=user_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Report operation not available")
    return report


async def _authorized_report(
    *,
    repository: AstrotypeV2Repository,
    db: AsyncSession,
    report_id: UUID,
    user_id: UUID,
    retry: RetrySelfV3Request | None = None,
    write: bool = False,
) -> models.NatalReport | None:
    """An authorized V3 identity is not a legacy report."""
    await _lock_report_owner(db, user_id, retry=write or retry is not None)
    chart_id = await repository.get_owned_report_chart_id(report_id=report_id, user_id=user_id)
    if chart_id is None and await repository.get_owned_self_edition_id(report_id=report_id, user_id=user_id) is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found")

    target = None
    if retry is not None:
        target = await _owned_generation_edition(db=db, generation_id=retry.generation_id, current_user=user_id)
    await _require_basic_report_access(db=db, user_id=user_id)
    # Never interpret a versioned command or a private edition as a legacy force request.
    if chart_id is None:
        if retry and target != report_id:
            raise HTTPException(409, "Retry not available")
        return None
    if retry is not None:
        if await self_cutover.self_mode(db) != "legacy":
            raise HTTPException(409, "new_edition_required")
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Report operation not available")
    report = await repository.get_report(report_id)
    if report is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Report not found")
    return report


async def _lock_report_owner(db: AsyncSession, user_id: UUID, *, retry: bool = False) -> None:
    # Auth predates the operation. Lock before profile/report rows and read a
    # scalar, not the cached User. Retries also serialize owner-scoped keys.
    query = select(User.is_verified).where(User.id == user_id, User.is_active.is_(True))
    verified = await db.scalar(query.with_for_update(read=not retry, key_share=retry))
    if verified is None:
        raise HTTPException(401, "User not found or inactive")
    if not verified:
        raise HTTPException(403, "Access denied")


async def _require_basic_report_access(*, db: AsyncSession, user_id: UUID) -> None:
    decision = await ReportAccessPolicy(EntitlementsService(db)).check(user_id, BASIC_REPORT_TYPE)
    if decision.allowed:
        return
    raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=decision.to_payload())


async def _load_profile(
    *,
    db: AsyncSession,
    chart: models.NatalChart | None,
    user_id: UUID,
) -> PersonProfile | None:
    if chart is None:
        return None
    result = await db.execute(
        select(PersonProfile).where(PersonProfile.id == chart.profile_id, PersonProfile.user_id == user_id)
    )
    return result.scalar_one_or_none()
