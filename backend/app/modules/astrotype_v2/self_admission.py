"""Owner-locked public admission to the durable Self outbox. No provider or broker I/O."""

import asyncio
import hashlib
import json
from typing import Any
from uuid import UUID, uuid4

from fastapi import HTTPException
from fastapi.responses import JSONResponse
from pydantic_settings import BaseSettings
from sqlalchemy import func, select, text

from app.config import settings
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2 import self_expert as expert
from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.api_runtime import self_receipt
from app.modules.astrotype_v2.outline import accepts_self_core
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.profiles.models import PersonProfile

NEW_EXPERT = expert.REPAIR


class SelfLimits(BaseSettings):
    self_v3_deadline_seconds: int = 1800
    self_v3_calls: int = 30
    self_v3_parallel: int = 2
    self_v3_input_bytes: int = 100000
    self_v3_five_enabled: bool = False
    self_v3_person_enabled: bool = False
    self_v3_expert_enabled: bool = False

    def policy(self) -> dict[str, Any]:
        # Resolve defaults only at admission. Workers always consult the saved edition.
        enabled = self.self_v3_five_enabled
        parallel = 5 if enabled and "self_v3_parallel" not in self.model_fields_set else self.self_v3_parallel
        limit = 160000 if enabled and "self_v3_input_bytes" not in self.model_fields_set else self.self_v3_input_bytes
        policy: dict[str, Any] = dict(
            seconds=self.self_v3_deadline_seconds,
            calls=self.self_v3_calls,
            parallel=parallel,
            lease=settings.LLM_TIMEOUT_SECONDS + 60,
            prompt=five.PROMPT if enabled else "self_chapter_v3_output",
            model=settings.LLM_MODEL,
            input_bytes=limit,
            attempts=3,
        )
        if self.self_v3_expert_enabled:
            policy.update(
                prompt=NEW_EXPERT,
                parallel=1,
                attempts=1,
                calls=min(4 if NEW_EXPERT == expert.REPAIR else 2, self.self_v3_calls),
                editor="proof_v2",
                fallback="checked_original",
                parser="self_md_v2",
            )
        elif enabled:
            if self.self_v3_person_enabled:
                policy["prompt"] = five.NAMED
            policy["editor"] = "self_edit_v1"
        return policy


def _calculate(profile: PersonProfile) -> m.SelfSnapshotV3:
    from importlib.metadata import version
    from pathlib import Path
    from zoneinfo import TZPATH, ZoneInfo

    from workers.tasks.astrotype_v2 import prepare_self_v3_evidence

    # Pin the actual TZif rules if the system database takes precedence over tzdata.
    ZoneInfo(profile.timezone)
    path = next((Path(root) / profile.timezone for root in TZPATH if (Path(root) / profile.timezone).is_file()), None)
    zone = hashlib.sha256(path.read_bytes()).hexdigest() if path else version("tzdata")
    data = prepare_self_v3_evidence(profile, accepts_core=accepts_self_core, zone_version=zone)
    context = data.snapshot["context"]
    sid = uuid4()
    limits = sorted(k for k, v in data.snapshot["proofs"].items() if v["status"] != "stable")
    self_packet(sid, data.claims, tuple(limits), proof_snapshot=data.snapshot)
    revision = hashlib.sha256(json.dumps([context, str(profile.updated_at)], sort_keys=True).encode()).hexdigest()
    return m.SelfSnapshotV3(
        id=sid,
        user_id=profile.user_id,
        profile_id=profile.id,
        source_revision=revision,
        engine_version=context["engine"],
        rules_version=context["rule"],
        chart=data.snapshot,
        facts=data.claims,
        limitations=limits,
        created_at=func.clock_timestamp(),
    )


async def reader_navigation(repo: AstrotypeV2Repository, uid: UUID, rid: UUID, mode: str) -> dict[str, Any]:
    if mode == "legacy":
        return {}
    pid = await repo.self_report_profile(uid, rid)
    active = await repo.get_self_publication(user_id=uid, profile_id=pid)
    history = await repo.self_history(uid, pid)
    candidate = await repo.session.scalar(
        select(m.SelfJobV3.edition_id)
        .where(
            m.SelfJobV3.user_id == uid,
            m.SelfJobV3.profile_id == pid,
            m.SelfJobV3.policy["predecessor"].astext == str(rid),
        )
        .order_by(m.SelfJobV3.created_at.desc())
        .limit(1)
    )
    if candidate and any(row["report_id"] == str(candidate) for row in history):
        candidate = None
    job = m.SelfJobV3
    previous = await repo.session.scalar(
        select(func.coalesce(job.policy["predecessor"].astext, job.policy["publication"]["previous"].astext)).filter_by(
            user_id=uid, profile_id=pid, edition_id=rid
        )
    )
    return dict(
        active_report_id=str(active) if active else None,
        previous_report_id=previous if any(x["report_id"] == previous for x in history) else None,
        history=sorted(history, key=lambda item: item["created_at"], reverse=True),
        candidate_report_id=str(candidate) if candidate else None,
        can_upgrade=mode == "v3_only"
        and settings.self_v3_write_enabled
        and active == rid
        and candidate is None
        and any(row["report_id"] == str(rid) and row["narrative_version"] == "self_v2" for row in history),
    )


def _receipt(pid: UUID, eid: UUID, gid: UUID, previous: str | None) -> JSONResponse:
    payload = self_receipt(pid, eid, gid)
    if previous:
        payload["previous_report_id"] = previous
    return JSONResponse(payload, status_code=202)


async def open_self(
    repo: AstrotypeV2Repository,
    uid: UUID,
    pid: UUID,
    *,
    mode: str,
    request_id: UUID | None,
    force: bool,
    upgrade: bool,
    target: UUID | None = None,
) -> JSONResponse:
    db = repo.session
    if force and not upgrade:
        raise HTTPException(409, "new_edition_required")
    ed, job, debit = m.SelfEditionV3, m.SelfJobV3, m.SelfQuotaDebitV3
    jobs = (
        select(
            ed.id, job.id, func.coalesce(job.policy["predecessor"].astext, job.policy["publication"]["previous"].astext)
        )
        .join(job, job.edition_id == ed.id)
        .where(ed.user_id == uid, ed.profile_id == pid)
    )
    if request_id:
        bound = await db.scalar(select(debit.edition_id).filter_by(user_id=uid, request_id=request_id))
        if bound:
            saved = (await db.execute(jobs.where(ed.id == bound))).one_or_none()
            if not saved or bool(saved[2]) != upgrade or (target and str(target) != saved[2]):
                raise HTTPException(409, "Request conflict")
            return _receipt(pid, *saved)
    existing = await repo.get_self_publication(user_id=uid, profile_id=pid, include_unfinished=True)
    if existing and not upgrade:
        return JSONResponse(self_receipt(pid, existing))
    # Both POST routes hold the publication owner's lock. Replay accepted keys
    # first, but never treat an active V3 (even with force) as an upgrade source.
    if upgrade and (
        not existing
        or (target and target != existing)
        or await repo.get_owned_report_chart_id(report_id=existing, user_id=uid) is None
    ):
        raise HTTPException(409, "Upgrade not available")
    latest = (await db.execute(jobs.order_by(ed.version.desc()).limit(1))).first()
    if latest and latest[0] != existing and (not existing or latest[2] == str(existing)):
        return _receipt(pid, *latest)
    if mode != "v3_only" or not settings.self_v3_write_enabled:
        raise HTTPException(503, "generation_paused")
    profile = await db.scalar(
        select(PersonProfile).filter_by(id=pid, user_id=uid).execution_options(populate_existing=True)
    )
    if not profile:
        raise HTTPException(404, "Profile not found")
    limits = SelfLimits()
    try:
        source = await asyncio.to_thread(_calculate, profile)
    except (ValueError, KeyError, OverflowError) as exc:
        reason = str(exc)
        if reason == "birth_time_method_unavailable":
            raise HTTPException(503, "Self generation unavailable") from None
        if reason not in {
            "birth_time_insufficient_core",
            "birth_place_clarification_required",
            "birth_time_coverage_incomplete",
        }:
            reason = "birth_time_clarification_required"
        raise HTTPException(422, reason) from None
    await db.execute(text("SET LOCAL synchronous_commit = on"))
    db.add(source)
    await db.flush()
    try:
        eid = await repo.admit_self_job(
            user_id=uid,
            profile_id=pid,
            snapshot_id=source.id,
            request_id=request_id or uuid4(),
            policy=limits.policy(),
            quota=None,
            predecessor=existing,
        )
    except ValueError as exc:
        raise HTTPException(429 if str(exc) == "quota_exhausted" else 409, "Self generation unavailable") from None
    gid = (await db.execute(select(job.id).filter_by(edition_id=eid))).scalar_one()
    await db.commit()
    return _receipt(pid, eid, gid, str(existing) if existing else None)
