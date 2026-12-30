"""Server-owned admission pin and final publication transaction for Self V3."""

from __future__ import annotations

import hashlib
import json
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import aliased

from app.config import settings
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2 import self_expert as expert
from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.access import BASIC_REPORT_TYPE
from app.modules.astrotype_v2.report_assembler import load_self_original
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.self_cutover import self_mode
from app.modules.authorization.report_access import ReportAccessPolicy
from app.modules.authorization.service import EntitlementsService
from app.modules.profiles.models import PersonProfile, ProfileActiveNatalReport, ProfileBirthDataRevision
from app.modules.users.models import User


async def publication_pin(repo: AstrotypeV2Repository, uid: UUID, pid: UUID, sid: UUID) -> dict[str, str | None]:
    """Fence snapshot writers before reading revisions in a fresh statement."""
    db = repo.session
    p, s = PersonProfile, m.SelfSnapshotV3
    profile = (
        await db.execute(
            select(
                p.name,
                p.birth_date,
                p.birth_time,
                p.birth_time_accuracy,
                p.birth_place,
                p.latitude,
                p.longitude,
                p.timezone,
                p.updated_at,
            )
            .filter_by(id=pid, user_id=uid)
            .with_for_update(read=True)
        )
    ).one()
    # A caller may have admitted an already obsolete snapshot. Its immutable
    # revision can never prove a newer profile, even if the profile then stays put.
    # A different revision supersedes this source, but sibling editions do not.
    newer = aliased(s)
    superseded = select(newer.id).where(
        newer.user_id == uid,
        newer.profile_id == pid,
        newer.created_at >= s.created_at,
        newer.source_revision != s.source_revision,
    )
    revision = await db.scalar(
        select(s.source_revision)
        .filter_by(id=sid, user_id=uid, profile_id=pid)
        .where(s.created_at >= profile.updated_at, ~superseded.exists())
    )
    previous = await repo.get_self_publication(user_id=uid, profile_id=pid)
    return {
        "profile": hashlib.sha256(json.dumps(tuple(profile), default=str).encode()).hexdigest(),
        "snapshot": str(sid),
        "revision": revision,
        "previous": str(previous) if previous else None,
    }


async def _switch(db: AsyncSession, ed: m.SelfEditionV3, job: m.SelfJobV3) -> bool:
    uid, pid = ed.user_id, ed.profile_id
    access = await ReportAccessPolicy(EntitlementsService(db)).check(uid, BASIC_REPORT_TYPE)
    if not access.allowed:
        return False
    active = await db.scalar(select(m.SelfActiveV3).filter_by(profile_id=pid).with_for_update())
    if active is not None and active.user_id != uid:
        return False
    if active is None:
        await db.scalar(select(ProfileActiveNatalReport.id).filter_by(profile_id=pid).with_for_update(read=True))
    pin = await publication_pin(AstrotypeV2Repository(db), uid, pid, ed.snapshot_id)
    if not pin["revision"] or pin != job.policy.get("publication"):
        return False
    try:
        if job.policy["prompt"] in expert.PROMPTS:
            from app.modules.astrotype_v2.segment_inputs import self_packet

            snap = await db.scalar(select(m.SelfSnapshotV3).filter_by(id=ed.snapshot_id, user_id=uid, profile_id=pid))
            if not snap or ed.plan != list(expert.STAGES):
                return False
            packet = self_packet(snap.id, snap.facts, tuple(snap.limitations), proof_snapshot=snap.chart)
            chapters = await db.scalars(
                select(m.SelfChapterV3).filter_by(edition_id=ed.id, user_id=uid, profile_id=pid)
            )
            payload = expert.assemble(
                snap.id, job.policy, packet, {c.chapter_key: (c.body, c.provenance) for c in chapters}
            )
        else:
            source, payload = await load_self_original(db, user_id=uid, profile_id=pid, edition_id=ed.id)
            if job.policy.get("editor"):
                from app.modules.astrotype_v2.self_edit_stage import accepted_bodies

                chosen = await accepted_bodies(db, ed, job)
                basis = {}
                if source.person:
                    rows = await db.scalars(
                        select(m.SelfChapterV3).filter_by(edition_id=ed.id, user_id=uid, profile_id=pid)
                    )
                    basis = five.public_basis(
                        source.packet, {c.chapter_key: c.body for c in rows}, chosen, named=source.named
                    )
                for section in payload["sections"]:
                    key = section["key"]
                    section["body"] = chosen[key]
                    if key in basis:
                        section["basis"] = basis[key]
    except ValueError:
        return False
    # NO KEY UPDATE permits a concurrent first V2 insert. Recheck the fallback
    # after assembly as well as locking any existing legacy pointer above.
    if active is None and pin != await publication_pin(AstrotypeV2Repository(db), uid, pid, ed.snapshot_id):
        return False
    if not settings.self_v3_write_enabled or await self_mode(db) not in {"legacy", "v3_only"}:
        return False
    db.add(m.SelfPublicationV3(user_id=uid, profile_id=pid, edition_id=ed.id, result=payload))
    await db.flush()
    if active is None:
        db.add(m.SelfActiveV3(user_id=uid, profile_id=pid, edition_id=ed.id))
    else:
        active.edition_id = ed.id
    return True


async def publish_self(factory: async_sessionmaker[AsyncSession], eid: UUID) -> None:
    """Retry only the committed completion checkpoint, never a provider call."""
    async with factory.begin() as db:
        route = (
            await db.execute(
                select(m.SelfJobV3.user_id, m.SelfJobV3.profile_id).filter_by(
                    edition_id=eid, stop_reason="publication_pending"
                )
            )
        ).one_or_none()
        if route is None:
            return
        uid, pid = route
        # Match admission (owner -> profile) then S08 (edition -> job). Rebind
        # all routing keys after waiting. NO KEY UPDATE permits foreign-key checks.
        owner = (
            await db.execute(select(User.is_active, User.is_verified).filter_by(id=uid).with_for_update(key_share=True))
        ).one_or_none()
        profile = await db.scalar(
            select(PersonProfile.id).filter_by(id=pid, user_id=uid).with_for_update(key_share=True)
        )
        if not owner or not profile:
            return
        ed = await db.scalar(
            select(m.SelfEditionV3).filter_by(id=eid, user_id=uid, profile_id=pid).with_for_update(key_share=True)
        )
        job = await db.scalar(
            select(m.SelfJobV3)
            .filter_by(edition_id=eid, user_id=uid, profile_id=pid, stop_reason="publication_pending")
            .with_for_update()
        )
        if not ed or not job:
            return
        revision = await db.scalar(
            select(ProfileBirthDataRevision)
            .filter_by(self_job_id=job.id, profile_id=pid, user_id=uid)
            .with_for_update()
        )
        # A late checkpoint must not replace the report after settings has
        # already returned a terminal failure for an expired correction.
        expired = (revision is not None or "editor" in job.policy) and job.deadline <= (
            await db.execute(select(func.clock_timestamp()))
        ).scalar_one()
        published = (
            not expired
            and settings.self_v3_write_enabled
            and owner.is_active
            and owner.is_verified
            and await _switch(db, ed, job)
        )
        job.stop_reason = None if published else "publication_rejected"
        job.dispatch_token = job.dispatch_until = None
        job.dispatched_at = func.clock_timestamp()
        # A V3 edition ID is not a legacy natal_reports FK. Resolve it through the job on read.
        if revision is not None:
            revision.status = "ready" if published else "failed"
            revision.error_code = None if published else "report_generation_failed"
