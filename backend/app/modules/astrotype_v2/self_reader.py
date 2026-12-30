"""Read an authorized Self edition. Never run recovery, publication or dispatch here."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Literal
from uuid import UUID, uuid4

from fastapi import HTTPException
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2 import self_expert as expert
from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.outline import SelfOutline, restore_self_outline
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.astrotype_v2.segment_validation import check_self_prose
from app.modules.astrotype_v2.self_jobs import _reserved, awaiting_clearance, exhaustion, resumable_chapters


@dataclass(frozen=True)
class Reading:
    edition: m.SelfEditionV3
    job: m.SelfJobV3
    plan: SelfOutline | None
    history: list[m.SelfAttemptV3]
    ready: set[str]
    published: bool

    @property
    def missing(self) -> set[str]:
        return set(self.plan.keys) - self.ready if self.plan else set()

    def status(self, now: datetime) -> str:
        if self.published:
            return "complete"
        if self.job.policy["prompt"] in expert.PROMPTS and self.job.stop_reason == "publication_pending":
            return "narrative_generating"
        if self.plan and not self.missing:
            return (
                "narrative_generating"
                if self.job.stop_reason in ("publication_pending", "editing_pending")
                and self.job.policy.get("publication", {}).get("revision")
                else "narrative_failed"
            )
        latest = {a.chapter_key: a for a in self.history if a.status != "cancelled"}
        active = any(
            a.status == "pending" or (a.status == "running" and a.lease_until and a.lease_until > now)
            for a in latest.values()
        )
        occupied = sum(
            a.status == "unknown" or (a.status == "running" and a.intent_at is not None) for a in latest.values()
        )
        policy = self.job.policy
        if active:
            return "narrative_generating"
        if (
            not self.job.stop_reason
            and not awaiting_clearance(self.history)
            and now < self.job.deadline
            and occupied < policy["parallel"]
        ):
            next_stage = five.preparation(
                policy["prompt"], {k for k, row in latest.items() if row.status == "succeeded"}
            )
            for key in five.tasks(policy["prompt"], self.missing) if self.plan else (next_stage,):
                if exhaustion(self.history, key, calls=policy["calls"], attempts=policy["attempts"]):
                    continue
                if policy["prompt"] in five.PROMPTS and _reserved(self.edition, self.job, self.history, key):
                    continue
                last = latest.get(key)
                if last is None or (last.status == "running" and last.intent_at is None):
                    return "narrative_generating" if self.plan else "deterministic_ready"
                if last.status == "failed" and (last.usage or {}).get("action") in (
                    ("defer", "repair", "regenerate") if key else ("defer",)
                ):
                    return "narrative_generating"
        return "partial" if self.ready else "narrative_failed"


async def read_state(db: AsyncSession, user_id: UUID, eid: UUID) -> Reading:
    edition = await db.scalar(select(m.SelfEditionV3).filter_by(id=eid, user_id=user_id))
    if not edition or edition.plan_version != "self_v3":
        raise ValueError("unsupported_edition")
    scope = dict(user_id=user_id, profile_id=edition.profile_id, edition_id=eid)
    job = await db.scalar(select(m.SelfJobV3).filter_by(**scope).with_for_update(read=True))
    if not job:
        raise ValueError("unavailable_job")
    frozen = await db.scalar(select(m.SelfSynthesisV3.outline).filter_by(**scope))
    plan = restore_self_outline(json.dumps(frozen).encode()) if frozen is not None else None
    if plan and list(plan.keys) != edition.plan:
        raise ValueError("invalid_plan")
    history = list(await db.scalars(select(m.SelfAttemptV3).filter_by(**scope).order_by(m.SelfAttemptV3.number)))
    if job.policy["prompt"] in expert.PROMPTS:
        published = await db.scalar(select(m.SelfPublicationV3.id).filter_by(**scope))
        if edition.plan != list(expert.STAGES) or plan:
            raise ValueError("invalid_expert_plan")
        return Reading(edition, job, None, history, set(), published is not None)
    chapter = m.SelfChapterV3
    provenance = dict(
        snapshot=str(edition.snapshot_id),
        plan=edition.plan_version,
        prompt=job.policy["prompt"],
        model=job.policy["model"],
    )
    ready: set[str] = set()
    for key, origin in await db.execute(select(chapter.chapter_key, chapter.provenance).filter_by(**scope)):
        if not plan or key not in five.tasks(job.policy["prompt"], plan.keys) or origin != provenance:
            raise ValueError("invalid_chapter")
        ready.update(five.keys(key) if job.policy["prompt"] in five.PROMPTS else (key,))
    publication = await db.scalar(select(m.SelfPublicationV3.id).filter_by(**scope))
    if publication and (not plan or ready != set(plan.keys)):
        raise ValueError("invalid_publication")
    return Reading(edition, job, plan, history, ready, publication is not None)


async def _first(db: AsyncSession, edition: m.SelfEditionV3) -> bool:
    scope = dict(user_id=edition.user_id, profile_id=edition.profile_id)
    if await db.scalar(select(m.SelfPublicationV3.id).filter_by(**scope).limit(1)):
        return False
    old = (
        select(m.NatalReport.id)
        .join(m.NatalChart)
        .where(
            m.NatalChart.profile_id == edition.profile_id,
            m.NatalChart.user_id == edition.user_id,
            m.NatalReport.status.in_(["ready", "complete"]),
        )
    )
    return not await db.scalar(old.limit(1))


async def _detail(db: AsyncSession, state: Reading, progress: dict[str, Any]) -> dict[str, Any]:
    ed = state.edition
    snapshot = await db.get(m.SelfSnapshotV3, ed.snapshot_id)
    if not snapshot:
        raise ValueError("missing_snapshot")
    packet = self_packet(snapshot.id, snapshot.facts, tuple(snapshot.limitations), proof_snapshot=snapshot.chart)
    calculation = {
        "facts": [json.loads(raw) for _, raw in packet.rows],
        "limitations": [{"body": body, "unavailable": field} for body, field in packet.limits],
    }
    narrative = None
    if state.job.policy["prompt"] in expert.PROMPTS and state.published:
        narrative = await db.scalar(
            select(m.SelfPublicationV3.result).filter_by(edition_id=ed.id, profile_id=ed.profile_id, user_id=ed.user_id)
        )
        if not narrative or set(narrative) != {"title", "blocks", "outline"}:
            raise ValueError("invalid_expert_publication")
    missing = []
    if state.plan and (state.published or (progress["status"] == "partial" and await _first(db, ed))):
        chapters = await db.scalars(select(m.SelfChapterV3).filter_by(edition_id=ed.id))
        bodies = five.expand(state.job.policy["prompt"], {c.chapter_key: c.body for c in chapters})
        if state.published and state.job.policy.get("editor") == "self_edit_v1":
            # Read the saved decision, never run the editor or reapply a patch on GET.
            decision = await db.scalar(
                select(m.SelfEditV1).filter_by(
                    edition_id=ed.id,
                    user_id=ed.user_id,
                    profile_id=ed.profile_id,
                    snapshot_id=ed.snapshot_id,
                    version="self_edit_v1",
                )
            )
            if not decision:
                raise ValueError("missing_editorial_decision")
            chosen = decision.bodies if decision.status == "accepted" else None
            if (
                state.job.policy["prompt"] in five.PROMPTS
                and decision.status == "failed"
                and decision.reason == "invalid_edit"
                and decision.intent_at
                and decision.finished_at
                and decision.patch is None
                and decision.bodies is None
            ):
                chosen = bodies
            if not chosen or chosen.keys() != bodies.keys():
                raise ValueError("invalid_editorial_decision")
            bodies = chosen
        sections = []
        for row in state.plan.chapters:
            key = row.topic.key
            header = dict(key=key, title=row.topic.title)
            if key not in bodies:
                missing.append(header)
                continue
            check_self_prose(bodies[key], packet.rows)
            sections.append({**header, "body": bodies[key]})
        narrative = {"sections": sections}
        if state.published:
            saved = await db.scalar(select(m.SelfPublicationV3.result).filter_by(edition_id=ed.id))
            if state.job.policy["prompt"] in five.PERSON_PROMPTS and isinstance(saved, dict):
                # Preserve published wording and labels across formatter upgrades.
                for section, frozen in zip(sections, saved["sections"], strict=True):
                    if isinstance(frozen.get("basis"), str):
                        section["basis"] = frozen["basis"]
            if narrative != saved:
                raise ValueError("invalid_publication")
    report = dict(
        id=str(ed.id),
        version=ed.version,
        narrative_version=ed.narrative_version,
        status=progress["status"],
        deterministic_payload=calculation,
        narrative_payload=narrative,
        missing_sections=missing,
    )
    return dict(report=report, progress=progress)


async def self_response(
    db: AsyncSession, user_id: UUID, eid: UUID, view: Literal["progress", "generation", "detail"]
) -> dict[str, Any]:
    try:
        state = await read_state(db, user_id, eid)
        status = state.status((await db.execute(select(func.clock_timestamp()))).scalar_one())
        stopped = status in ("partial", "narrative_failed")
        progress = dict(
            narrative_version="self_v3",
            generation_id=str(state.job.id),
            report_id=str(eid),
            status=status,
            ready_segments=len(state.ready) if state.plan else None,
            total_segments=len(state.plan.keys) if state.plan else None,
            failed_segments=(len(state.missing) if stopped else 0) if state.plan else None,
            can_retry=stopped
            and bool(await resumable_chapters(db, state.edition, state.job, state.history, state.missing)),
            error_code="chapter_unavailable" if status == "partial" else "narrative_unavailable" if stopped else None,
        )
        if state.published and state.job.policy["prompt"] in expert.PROMPTS:
            progress.update(ready_segments=1, total_segments=1, failed_segments=0)
        if view == "detail":
            return await _detail(db, state, progress)
        if view == "generation":
            path = f"/api/v1/astrotype-v2/reports/{eid}"
            return {**progress, "links": {"progress": path + "/progress", "report": path}}
        return progress
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        raise HTTPException(409, "Report operation not available") from None


async def accept_retry(db: AsyncSession, uid: UUID, eid: UUID, gid: UUID, request_id: UUID) -> dict[str, str]:
    """Owner and exact edition/job locked by the route. Replays never re-arm a consumed decision."""
    attempt = m.SelfAttemptV3
    previous = (
        await db.execute(
            select(attempt.edition_id, attempt.usage["retry_id"].astext)
            .where(attempt.user_id == uid, attempt.usage["retry_request"].astext == str(request_id))
            .distinct()
        )
    ).one_or_none()
    if previous:
        if previous[0] != eid:
            raise HTTPException(409, "Retry conflict")
        retry_id = previous[1]
    else:
        await db.execute(text("SET LOCAL synchronous_commit = on"))
        await db.execute(text("SELECT pg_advisory_xact_lock_shared(hashtext('self_v3:deepseek:limit'))"))
        try:
            state = await read_state(db, uid, eid)
            if state.published or state.job.id != gid:
                raise ValueError("incompatible_retry")
            rows = await resumable_chapters(db, state.edition, state.job, state.history, state.missing)
            now = (await db.execute(select(func.clock_timestamp()))).scalar_one()
            if not rows or now >= state.job.deadline:
                raise ValueError("retry_unavailable")
        except (ValueError, TypeError, KeyError, AttributeError, IndexError):
            raise HTTPException(409, "Retry not available") from None
        retry_id = str(uuid4())
        for row in rows:
            spent = exhaustion(
                state.history, row.chapter_key, calls=state.job.policy["calls"], attempts=state.job.policy["attempts"]
            )
            row.usage = {
                **(row.usage or {}),
                "retry_request": str(request_id),
                "retry_id": retry_id,
                "action": "released" if spent else "regenerate",
                "not_before": now.isoformat(),
            }
        state.job.dispatch_token = state.job.dispatch_until = state.job.dispatched_at = None
        await db.commit()
    return dict(
        narrative_version="self_v3", report_id=str(eid), generation_id=str(gid), retry_id=retry_id, status="queued"
    )
