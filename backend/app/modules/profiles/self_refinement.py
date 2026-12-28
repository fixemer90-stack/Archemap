"""Bind a validated, locked profile correction to the durable Self V3 outbox."""

import asyncio
from uuid import UUID, uuid4

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.exceptions import AuthorizationError, ConflictError, ValidationError
from app.modules.astrotype_v2.access import BASIC_REPORT_TYPE
from app.modules.astrotype_v2.models import SelfActiveV3, SelfEditionV3, SelfJobV3, SelfSnapshotV3
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.self_admission import SelfLimits, _calculate
from app.modules.astrotype_v2.self_reader import read_state
from app.modules.authorization.report_access import ReportAccessPolicy
from app.modules.authorization.service import EntitlementsService
from app.modules.profiles.models import PersonProfile, ProfileBirthDataRevision
from app.modules.profiles.refinement import BirthDataNoChangesError


async def admit_refinement(db: AsyncSession, profile: PersonProfile) -> UUID:
    uid, pid = profile.user_id, profile.id
    access = await ReportAccessPolicy(EntitlementsService(db)).check(uid, BASIC_REPORT_TYPE)
    if not access.allowed:
        raise AuthorizationError("Self access denied", code="self_access_denied")
    await db.execute(text("SET LOCAL synchronous_commit = on"))
    await db.flush()
    # The new timestamp is part of the source revision and publication fence.
    await db.refresh(profile)
    try:
        source = await asyncio.to_thread(_calculate, profile)
    except (ValueError, KeyError, OverflowError) as exc:
        code = str(exc)
        if code == "birth_time_method_unavailable":
            raise ConflictError("Self generation unavailable", code="birth_data_refinement_disabled") from None
        if code not in {
            "birth_time_insufficient_core",
            "birth_place_clarification_required",
            "birth_time_coverage_incomplete",
        }:
            code = "birth_time_clarification_required"
        raise ValidationError("Birth data requires clarification", code=code) from None
    # A failed correction may have changed the profile but left its prior
    # publication active. Compare frozen birth inputs, not timestamps or engine versions.
    active = await db.scalar(
        select(SelfSnapshotV3.chart["context"])
        .join(SelfEditionV3, SelfEditionV3.snapshot_id == SelfSnapshotV3.id)
        .join(SelfActiveV3, SelfActiveV3.edition_id == SelfEditionV3.id)
        .where(SelfActiveV3.user_id == uid, SelfActiveV3.profile_id == pid)
    )
    if active and all(active.get(key) == source.chart["context"][key] for key in ("source", "zone", "accuracy", "utc")):
        raise BirthDataNoChangesError
    db.add(source)
    await db.flush()
    repo = AstrotypeV2Repository(db)
    previous = await repo.get_self_publication(user_id=uid, profile_id=pid, include_unfinished=True)
    limits = SelfLimits()
    try:
        eid = await repo.admit_self_job(
            user_id=uid,
            profile_id=pid,
            snapshot_id=source.id,
            # The revision owns the client key; keep this namespace separate from direct orders.
            request_id=uuid4(),
            quota=None,
            predecessor=previous,
            policy=dict(
                seconds=limits.self_v3_deadline_seconds,
                calls=limits.self_v3_calls,
                parallel=limits.self_v3_parallel,
                lease=settings.LLM_TIMEOUT_SECONDS + 60,
                prompt="self_chapter_v3_output",
                model=settings.LLM_MODEL,
                input_bytes=limits.self_v3_input_bytes,
                attempts=3,
            ),
        )
    except ValueError:
        raise ConflictError("Self generation unavailable", code="birth_data_refinement_disabled") from None
    job = (await db.scalars(select(SelfJobV3).filter_by(edition_id=eid, user_id=uid, profile_id=pid))).one()
    if job.policy.get("publication", {}).get("revision") != source.source_revision:
        raise ConflictError("Self generation unavailable", code="birth_data_refinement_disabled")
    return job.id


async def refinement_progress(db: AsyncSession, revision: ProfileBirthDataRevision) -> tuple[str, UUID | None]:
    """Use the reader's retry/expiry semantics, but never offer an incomplete edition."""
    uid, pid = revision.user_id, revision.profile_id
    eid = await db.scalar(select(SelfJobV3.edition_id).filter_by(id=revision.self_job_id, user_id=uid, profile_id=pid))
    if not eid:
        return "failed", None
    try:
        state = await read_state(db, uid, eid)
        now = (await db.execute(select(func.clock_timestamp()))).scalar_one()
        status = state.status(now)
    except (ValueError, KeyError, TypeError, IndexError, AttributeError):
        return "failed", None
    if status == "complete":
        active = await db.scalar(select(SelfActiveV3.edition_id).filter_by(user_id=uid, profile_id=pid))
        return ("ready", eid) if active == eid else ("failed", None)
    if now >= state.job.deadline or status in {"partial", "narrative_failed"}:
        return "failed", None
    return ("processing" if state.history else "queued"), None


async def reconcile_refinements(db: AsyncSession, limit: int) -> None:
    """Project stopped jobs (including pre-publication failures) for the monitor, not on GET."""
    rev, job = ProfileBirthDataRevision, SelfJobV3
    # The cutover is irreversible. No legacy worker can finish queued work now.
    await db.execute(
        update(rev)
        .where(rev.generation_id.is_not(None), rev.status.in_(("queued", "processing")))
        .values(status="failed", error_code="report_generation_failed")
    )
    rows = await db.scalars(
        select(rev)
        .join(job, job.id == rev.self_job_id)
        .where(rev.status.in_(("queued", "processing")))
        .order_by((job.deadline <= func.now()).desc(), job.stop_reason.is_(None), job.deadline, rev.id)
        .limit(limit)
        .with_for_update(of=job, skip_locked=True)
    )
    for revision in rows:
        status, _ = await refinement_progress(db, revision)
        if status != revision.status:
            revision.status = status
            revision.error_code = "report_generation_failed" if status == "failed" else None
