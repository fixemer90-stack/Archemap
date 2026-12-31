"""Editorial transactions. Never hold a session open across provider I/O."""

from datetime import timedelta
from uuid import UUID, uuid4

import httpx
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.access import BASIC_REPORT_TYPE
from app.modules.astrotype_v2.llm_segments import _input_bytes
from app.modules.astrotype_v2.self_cutover import self_mode
from app.modules.astrotype_v2.self_editor import Decision, Manuscript, editor_messages, load_manuscript, review
from app.modules.astrotype_v2.self_jobs import _job, _lock, _now, retry_source_current
from app.modules.authorization.report_access import ReportAccessPolicy
from app.modules.authorization.service import EntitlementsService
from app.modules.llm.exceptions import LLMError, LLMInvalidResponseError
from app.modules.llm.providers.deepseek import DeepSeekProvider
from app.modules.llm.usage import capture_provider_usage
from app.modules.profiles.models import PersonProfile
from app.modules.users.models import User


async def checkpoint(db: AsyncSession, ed: m.SelfEditionV3, job: m.SelfJobV3) -> None:
    scope = dict(user_id=ed.user_id, profile_id=ed.profile_id, edition_id=ed.id)
    try:
        source = await load_manuscript(db, **scope)
    except ValueError:
        job.stop_reason = "publication_rejected"
        return
    db.add(
        m.SelfEditV1(
            **scope, snapshot_id=ed.snapshot_id, digest=source.digest, version=job.policy["editor"], status="pending"
        )
    )
    job.stop_reason = "editing_pending"


Factory = async_sessionmaker[AsyncSession]


async def _locked(db: AsyncSession, eid: UUID) -> tuple[m.SelfJobV3, m.SelfEditV1, Manuscript] | None:
    route = (
        await db.execute(
            select(m.SelfJobV3.user_id, m.SelfJobV3.profile_id).filter_by(edition_id=eid, stop_reason="editing_pending")
        )
    ).one_or_none()
    if not route:
        return None
    uid, pid = route
    owner = await db.scalar(select(User).filter_by(id=uid).with_for_update(read=True))
    profile = await db.scalar(select(PersonProfile.id).filter_by(id=pid, user_id=uid).with_for_update(read=True))
    ed = await _lock(db, eid)
    if not ed or (ed.user_id, ed.profile_id) != (uid, pid):
        return None
    job = await _job(db, eid)
    if job.stop_reason != "editing_pending":
        return None
    scope = dict(edition_id=eid, user_id=uid, profile_id=pid)
    row = await db.scalar(select(m.SelfEditV1).filter_by(**scope).with_for_update())
    if not row:
        job.stop_reason = "publication_rejected"
        return None
    current = bool(
        owner
        and owner.is_active
        and owner.is_verified
        and profile
        and row.snapshot_id == ed.snapshot_id
        and row.version == job.policy.get("editor") == "self_edit_v1"
        and await retry_source_current(db, ed, job)
        and (await ReportAccessPolicy(EntitlementsService(db)).check(uid, BASIC_REPORT_TYPE)).allowed
    )
    try:
        source = await load_manuscript(db, **scope) if current else None
    except ValueError:
        source = None
    if not source or source.digest != row.digest:
        row.status, row.reason, job.stop_reason = "rejected", "source_changed", "publication_rejected"
        row.finished_at = await _now(db)
        return None
    return job, row, source


async def intent(factory: Factory, eid: UUID, model: str) -> tuple[UUID, Manuscript, int] | None:
    async with factory.begin() as db:
        await db.execute(text("SET LOCAL synchronous_commit = on"))
        if not settings.self_v3_write_enabled:
            return None
        state = await _locked(db, eid)
        if not state:
            return None
        job, row, source = state
        policy = job.policy
        now = await _now(db)
        if row.status == "sent":
            if not row.expires or now >= row.expires:
                row.status, row.reason, job.stop_reason = "unknown", "outcome_unknown", "editing_unknown"
                row.finished_at = now
            return None
        if row.status != "pending" or row.intent_at or policy["model"] != model:
            return None
        if await self_mode(db) not in {"legacy", "v3_only"}:
            return None
        calls = await db.scalar(select(func.count(m.SelfAttemptV3.intent_at)).filter_by(edition_id=eid))
        limit = int(policy["input_bytes"])
        reason = None
        if (calls or 0) >= policy["calls"]:
            reason = "calls_exhausted"
        elif _input_bytes(editor_messages(source)) > limit:
            reason = "self_context_exceeded"
        now = await _now(db)
        if now >= job.deadline:
            reason = "deadline"
        if reason:
            row.status, row.reason, job.stop_reason = "failed", reason, "editing_failed"
            row.finished_at = now
            return None
        token = uuid4()
        row.status, row.token, row.intent_at = "sent", token, now
        row.expires = min(job.deadline, now + timedelta(seconds=policy["lease"]))
        return token, source, limit


async def settle(
    factory: Factory, eid: UUID, token: UUID, decision: Decision | None, reason: str, usage: dict[str, int]
) -> None:
    async with factory.begin() as db:
        state = await _locked(db, eid)
        if not state:
            return
        job, row, source = state
        if row.status != "sent" or row.token != token:
            return
        now = await _now(db)
        row.finished_at, row.usage = now, usage
        if not row.expires or now >= row.expires or reason == "outcome_unknown":
            row.status, row.reason, job.stop_reason = "unknown", "outcome_unknown", "editing_unknown"
        elif decision is None:
            row.status, row.reason, job.stop_reason = "failed", reason, "editing_failed"
            if source.accepted.five and reason == "invalid_edit":
                job.stop_reason = "publication_pending"
        elif decision.digest != source.digest or source.apply(decision.patch, decision.digest) != dict(decision.bodies):
            row.status, row.reason, job.stop_reason = "rejected", "source_changed", "publication_rejected"
        else:
            row.patch, row.bodies = decision.patch.model_dump(), dict(decision.bodies)
            row.status = "accepted"
            job.stop_reason = "publication_pending"
        job.dispatch_token = job.dispatch_until = job.dispatched_at = None


async def process_edit(factory: Factory, eid: UUID, provider: DeepSeekProvider) -> None:
    if provider.max_retries != 0:
        raise ValueError("self_provider_policy")
    claim = await intent(factory, eid, provider.model_name)
    if not claim:
        return
    token, source, limit = claim
    result = None
    reason = "invalid_edit"
    with capture_provider_usage() as usage:
        try:
            result = await review(provider, source, limit_bytes=limit)
        except (ValueError, LLMInvalidResponseError):
            reason = "invalid_edit"
        except (LLMError, httpx.HTTPError):
            reason = "outcome_unknown"
    await settle(factory, eid, token, result, reason, usage.to_payload())


async def accepted_bodies(db: AsyncSession, ed: m.SelfEditionV3, job: m.SelfJobV3) -> dict[str, str]:
    from app.modules.astrotype_v2.self_editor import Edit

    scope = dict(user_id=ed.user_id, profile_id=ed.profile_id, edition_id=ed.id)
    row = await db.scalar(select(m.SelfEditV1).filter_by(**scope).with_for_update(read=True))
    if not row or row.snapshot_id != ed.snapshot_id or row.version != job.policy["editor"]:
        raise ValueError("missing_editorial_decision")
    source = await load_manuscript(db, **scope)
    if (
        job.policy["prompt"] in five.PROMPTS
        and source.accepted.five
        and row.status == "failed"
        and row.reason == "invalid_edit"
        and row.digest == source.digest
        and row.intent_at
        and row.finished_at
        and row.patch is None
        and row.bodies is None
    ):
        return dict(source.bodies)
    if (
        row.status != "accepted"
        or not row.bodies
        or source.apply(Edit.model_validate(row.patch), row.digest) != row.bodies
    ):
        raise ValueError("invalid_editorial_decision")
    return row.bodies
