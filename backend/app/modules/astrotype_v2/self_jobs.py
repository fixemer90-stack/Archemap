"""Short database transactions for Self V3. No provider I/O inside a transaction."""

from __future__ import annotations

import json
import secrets
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any
from uuid import UUID, uuid4

from sqlalchemy import DateTime, cast, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import self_expert as expert
from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.access import BASIC_REPORT_TYPE
from app.modules.astrotype_v2.models import SelfAttemptV3 as Attempt
from app.modules.astrotype_v2.models import (
    SelfChapterV3,
    SelfPersonV1,
    SelfPublicationV3,
    SelfResearchV1,
    SelfSnapshotV3,
    SelfSynthesisV3,
)
from app.modules.astrotype_v2.models import SelfEditionV3 as Edition
from app.modules.astrotype_v2.models import SelfJobV3 as Job
from app.modules.astrotype_v2.outline import accepts_self_core
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.segment_inputs import SelfPacket, self_packet
from app.modules.astrotype_v2.self_cutover import self_mode
from app.modules.astrotype_v2.self_prompts_v3 import PORTRAIT_PROMPTS
from app.modules.astrotype_v2.self_publication import publication_pin
from app.modules.authorization.report_access import ReportAccessPolicy
from app.modules.authorization.service import EntitlementsService
from app.modules.llm.usage import ProviderUsageCapture, capture_provider_usage
from app.modules.profiles.models import PersonProfile
from app.modules.users.models import User

_usage: ContextVar[tuple[UUID, ProviderUsageCapture] | None] = ContextVar("self_attempt_usage", default=None)


@contextmanager
def capture_self_usage(token: UUID) -> Iterator[None]:
    with capture_provider_usage() as capture:
        previous = _usage.set((token, capture))
        try:
            yield
        finally:
            _usage.reset(previous)


def _save_usage(row: Attempt) -> None:
    current = _usage.get()
    if current is None or current[0] != row.lease_token:
        return
    capture = current[1]
    # One admitted HTTP call per intent. Link to the existing analytics event,
    # never emit a second event or attribute a multi-call sum to one attempt.
    if len(capture.attempts) == 1:
        row.usage = {
            **(row.usage or {}),
            "transport_attempt_id": str(capture.attempts[0].attempt_id),
            "provider_usage": capture.to_payload(),
        }


async def _lock(db: AsyncSession, eid: UUID) -> Edition | None:
    ed: Edition | None = await db.scalar(select(Edition).where(Edition.id == eid).with_for_update(key_share=True))
    return ed


async def _now(db: AsyncSession) -> datetime:
    value: datetime = (await db.execute(select(func.clock_timestamp()))).scalar_one()
    return value


async def _history(db: AsyncSession, eid: UUID) -> list[Attempt]:
    return list(await db.scalars(select(Attempt).where(Attempt.edition_id == eid).order_by(Attempt.number)))


async def _owned(db: AsyncSession, ed: Edition, key: str, token: UUID) -> Attempt | None:
    row = await db.scalar(
        select(Attempt)
        .where(
            Attempt.edition_id == ed.id,
            Attempt.chapter_key == key,
            Attempt.lease_token == token,
            Attempt.status == "running",
        )
        .with_for_update()
    )
    if row and row.lease_until and row.lease_until > await _now(db):
        return row
    return None


_JOB_PROMPTS = (
    *expert.PROMPTS,
    *five.PROMPTS,
    "self_chapter_v3_free",
    "self_chapter_v3_explicit",
    "self_chapter_v3_depth",
    "self_chapter_v3_wording",
    "self_chapter_v3_output",
    *PORTRAIT_PROMPTS,
)


async def _request(db: AsyncSession, ed: Edition, key: str, job: Job) -> ll.SelfRequest:
    repo = AstrotypeV2Repository(db)
    if key and key not in ("research", "person") and job.policy["prompt"] not in expert.PROMPTS:
        accepted = await repo.load_self_synthesis(user_id=ed.user_id, profile_id=ed.profile_id, edition_id=ed.id)
        if not accepted:
            raise ValueError("missing_synthesis")
        return ll.SelfRequest(accepted, key, job.policy["prompt"])
    source = await repo.load_self_edition(user_id=ed.user_id, profile_id=ed.profile_id, edition_id=ed.id)
    if not source:
        raise ValueError("missing_self_edition")
    research = None
    if job.policy["prompt"] in five.PROMPTS and key in ("person", ""):
        checkpoint = SelfPersonV1 if job.policy["prompt"] in five.PERSON_PROMPTS and not key else SelfResearchV1
        research = await db.scalar(
            select(checkpoint.portrait).filter_by(edition_id=ed.id, user_id=ed.user_id, profile_id=ed.profile_id)
        )
        if not research:
            raise ValueError("missing_research")
    first = next(a for a in await _history(db, ed.id) if a.chapter_key == key)
    packet = self_packet(
        source.snapshot_id,
        source.facts,
        source.limitations,
        scope=(first.usage or {})["scope"],
        proof_snapshot=source.chart,
    )
    if job.policy["prompt"] in expert.PROMPTS and key in expert.PROOF_KEYS:
        draft = await db.scalar(
            select(SelfChapterV3).filter_by(
                edition_id=ed.id, user_id=ed.user_id, profile_id=ed.profile_id, chapter_key="expert"
            )
        )
        if not draft or draft.provenance != expert.origin(
            ed.snapshot_id, job.policy, expert.checked(draft.body, packet).digest
        ):
            raise ValueError("stale_source")
        answers: tuple[str, ...] = ()
        if job.policy["prompt"] == expert.REPAIR:
            previous = await db.scalars(
                select(SelfChapterV3)
                .filter_by(edition_id=ed.id, user_id=ed.user_id, profile_id=ed.profile_id)
                .where(SelfChapterV3.chapter_key != "expert")
            )
            answers = expert.chain(
                ed.snapshot_id,
                job.policy,
                packet,
                draft.body,
                {c.chapter_key: (c.body, c.provenance) for c in previous},
                final=False,
            )
            if len(answers) != expert.PROOF_KEYS.index(key):
                raise ValueError("invalid_proof_round")
        return ll.SelfRequest(
            packet,
            key,
            job.policy["prompt"],
            research=draft.body,
            original_digest=draft.provenance["digest"],
            proof_answers=answers,
        )
    return ll.SelfRequest(packet, key or None, job.policy["prompt"], research=research)


def _recover(job: Job, history: list[Attempt], now: datetime) -> None:
    for row in history:
        if row.status == "running" and (not row.lease_until or row.lease_until <= now):
            row.status = "unknown" if row.intent_at else "cancelled"
            row.error_code = "outcome_unknown" if row.intent_at else "lease_expired"
            if row.intent_at:
                row.usage = {**(row.usage or {}), "action": "reconcile"}
            _record_failure_limits(job, history, row, now)


def _attempts_spent(history: list[Attempt], key: str, attempts: int) -> bool:
    limit = min(3, attempts) if key else attempts
    return sum(a.intent_at is not None and a.chapter_key == key for a in history) >= limit


def exhaustion(history: list[Attempt], key: str, *, calls: int, attempts: int) -> str | None:
    if sum(row.intent_at is not None for row in history) >= calls:
        return "calls_exhausted"
    if _attempts_spent(history, key, attempts):
        return "attempts_exhausted"
    return None


async def _job(db: AsyncSession, eid: UUID) -> Job:
    job: Job | None = await db.scalar(select(Job).where(Job.edition_id == eid).with_for_update(key_share=True))
    if not job:
        raise ValueError("missing_self_job")
    if job.policy["prompt"] not in _JOB_PROMPTS:
        raise ValueError("incompatible_prompt")
    return job


def _blocked(job: Job, history: list[Attempt], key: str, now: datetime) -> bool:
    if job.stop_reason:
        return True
    if now >= job.deadline:
        job.stop_reason = "deadline_exhausted"
    else:
        reason = exhaustion(history, key, calls=job.policy["calls"], attempts=job.policy["attempts"])
        if key and reason == "attempts_exhausted":
            return True
        job.stop_reason = reason
    return bool(job.stop_reason)


def _record_failure_limits(job: Job, history: list[Attempt], row: Attempt, now: datetime) -> None:
    # The last chapter attempt can also spend the final call of the edition.
    if row.chapter_key and row.intent_at and _attempts_spent(history, row.chapter_key, job.policy["attempts"]):
        row.usage = {**(row.usage or {}), "stop_reason": "attempts_exhausted"}
    _blocked(job, history, row.chapter_key, now)


def _reserved(ed: Edition, job: Job, history: list[Attempt], key: str) -> bool:
    """Leave one call per unstarted chapter, including any claims awaiting intent."""
    sent = [a.chapter_key for a in history if a.intent_at is not None]
    remaining = len(set(five.tasks(job.policy["prompt"], ed.plan)) - set(sent))
    if job.policy["prompt"] in five.PROMPTS:
        remaining += 1 + int("" not in sent) + int(job.policy["prompt"] in five.PERSON_PROMPTS and "person" not in sent)
    # The plan is keyed by the empty string. Preserve historical retry policies.
    if not key and job.policy["prompt"] not in five.PERSON_PROMPTS:
        return False
    return key in sent and job.policy["calls"] - len(sent) <= remaining


def _due(now: datetime, header: str | None, previous: int) -> datetime:
    value = (header or "").strip()
    if value.isascii() and value.isdecimal():
        try:
            return now + timedelta(seconds=int(value))
        except (OverflowError, ValueError):
            # Never turn an unrepresentably long supplier wait into an early retry.
            return datetime.max.replace(tzinfo=UTC)
    if value:
        try:
            date = parsedate_to_datetime(value)
            if date.tzinfo is not None:
                return max(now, date.astimezone(UTC))
        except (ValueError, TypeError, OverflowError):
            pass
    return now + timedelta(seconds=5 * 2 ** min(previous, 6))


async def _deferred(db: AsyncSession, job: Job) -> dict[str | None, datetime]:
    """None blocks every key. DeepSeek is the only V3 transport; unknown scopes are shared."""
    scope = Attempt.usage["limit_scope"].astext
    until = cast(Attempt.usage["not_before"].astext, DateTime(timezone=True))
    rows = await db.execute(
        select(scope, Attempt.chapter_key, until)
        .join(Job, Job.edition_id == Attempt.edition_id)
        .where(
            Attempt.error_code == "rate_limited",
            until > func.clock_timestamp(),
            or_(
                Attempt.edition_id == job.edition_id,
                scope == "provider",
                (scope == "model") & (Job.policy["model"].astext == job.policy["model"]),
            ),
        )
        .distinct()
    )
    delays: dict[str | None, datetime] = {}
    for kind, key, due in rows:
        limit = key if kind == "chapter" else None
        delays[limit] = max(delays.get(limit, due), due)
    return delays


# Dispatcher leases are always UUID4. A nil token is a timer, never a receipt.
_PARKED = UUID(int=0)


def _rearm(
    ed: Edition,
    job: Job,
    history: list[Attempt],
    delays: dict[str | None, datetime],
    now: datetime,
    *,
    inspecting: bool = False,
    claiming: bool = False,
) -> None:
    """Project all outstanding decisions onto one timer under the edition and job locks.

    The shared barrier applies to every eligible key. Local barriers compete by
    earliest due time, including elapsed decisions absent from the barrier query.
    A claim replaces its decision until lease expiry; an unknown outcome never
    releases capacity or authorizes another send.
    """
    if job.stop_reason:
        return
    latest = {a.chapter_key: a for a in history if a.status != "cancelled"}
    running = [a for a in latest.values() if a.status == "running"]
    wakes = [a.lease_until for a in running if a.lease_until is not None]
    occupied = len(running) + sum(a.status == "unknown" for a in latest.values())
    if occupied < job.policy["parallel"]:
        synthesis = latest.get("")
        study = latest.get("research")
        next_stage = five.preparation(
            job.policy["prompt"], {k for k, row in latest.items() if row.status == "succeeded"}
        )
        keys = (
            five.tasks(job.policy["prompt"], ed.plan)
            if synthesis and synthesis.status == "succeeded"
            else (next_stage,)
        )
        for key in keys:
            previous = latest.get(key)
            if previous is None:
                # The initial synthesis already has a delivery. After synthesis,
                # untouched chapters are independent work even when no retry can
                # spend the remaining reserve. A new claim already arms its
                # lease; a result freeing a slot must wake work independently
                # of any other consumer still holding a lease.
                if ((not key and not study) or claiming) and None not in delays and key not in delays:
                    continue
                due = now
            else:
                decision = previous.usage or {}
                if (
                    previous.status != "failed"
                    or not previous.intent_at
                    or not previous.lease_token
                    or decision.get("action") not in {"repair", "regenerate", "defer"}
                    or (not key and decision.get("action") != "defer")
                    or _attempts_spent(history, key, job.policy["attempts"])
                    or _reserved(ed, job, history, key)
                ):
                    continue
                due = datetime.fromisoformat(decision["not_before"])
            wakes.append(max(due, delays.get(key, due), delays.get(None, due)))
    if wakes:
        earliest = min(job.deadline, min(wakes))
        # A publisher already owns delivery of currently due work. Inspection
        # alone cannot revoke it. A new claim, outcome or future timer must.
        if inspecting and earliest <= now and job.dispatch_token not in (None, _PARKED):
            return
        job.dispatched_at = None
        job.dispatch_token = _PARKED
        job.dispatch_until = earliest
    elif job.dispatch_token == _PARKED:
        # Never settle a real publisher's lease on its behalf.
        job.dispatch_token = None
        job.dispatch_until = None
        job.dispatched_at = now


async def retry_source_current(db: AsyncSession, ed: Edition, job: Job) -> bool:
    """Use the admission pin, not the current profile as a replacement source."""
    if job.policy.get("prompt") not in _JOB_PROMPTS or not job.policy.get("publication"):
        return False
    pin = await publication_pin(AstrotypeV2Repository(db), ed.user_id, ed.profile_id, ed.snapshot_id)
    return bool(pin["revision"]) and pin == job.policy["publication"]


async def _manual_access(db: AsyncSession, eid: UUID) -> bool | None:
    # Lock in the same order as admission and publication, before the edition.
    route = (
        await db.execute(
            select(Attempt.user_id, Attempt.profile_id)
            .where(Attempt.edition_id == eid, Attempt.usage["retry_id"].astext.is_not(None))
            .limit(1)
        )
    ).one_or_none()
    if not route:
        return None
    uid, pid = route
    owner = await db.scalar(
        select(User.id).filter_by(id=uid, is_active=True, is_verified=True).with_for_update(read=True)
    )
    if not owner or not await db.scalar(
        select(PersonProfile.id).filter_by(id=pid, user_id=uid).with_for_update(read=True)
    ):
        return False
    return (await ReportAccessPolicy(EntitlementsService(db)).check(uid, BASIC_REPORT_TYPE)).allowed


def awaiting_clearance(history: list[Attempt]) -> bool:
    # Clearing the server halt is not a reader command. A duplicate delivery
    # must not start siblings until accept_retry has persisted a receipt.
    return any(a.error_code == "provider_auth" and (a.usage or {}).get("action") == "halt" for a in history)


async def resumable_chapters(
    db: AsyncSession, ed: Edition, job: Job, history: list[Attempt], missing: set[str]
) -> list[Attempt]:
    """Only a cleared supplier halt permits a new reader decision. Never consume a scheduled retry."""
    if (
        not settings.self_v3_write_enabled
        or not missing
        or job.stop_reason
        or job.dispatch_token not in (None, _PARKED)
        or any(a.status in ("running", "pending", "unknown") for a in history)
    ):
        return []
    latest = {a.chapter_key: a for a in history if a.status != "cancelled"}
    halted = []
    runnable = []
    for key in five.tasks(job.policy["prompt"], ed.plan):
        if key not in five.tasks(job.policy["prompt"], missing):
            continue
        spent = exhaustion(history, key, calls=job.policy["calls"], attempts=job.policy["attempts"])
        if not spent:
            runnable.append(key)
        row = latest.get(key)
        if row is None:
            # Never started: no predecessor to rewrite. The normal worker
            # will prioritize these keys once the halted attempt is released.
            continue
        if (
            row.status != "failed"
            or not row.intent_at
            or not row.lease_token
            or row.error_code != "provider_auth"
            or (row.usage or {}).get("action") != "halt"
        ):
            if spent:
                continue
            return []
        # A receipt releases the halt for the edition, not the chapter cap.
        halted.append(row)
    if not halted or not runnable or not await retry_source_current(db, ed, job):
        return []
    delayed = await _deferred(db, job)
    if None in delayed or any(key in delayed for key in runnable):
        return []
    # Revalidate the frozen inputs and context budget without sending anything.
    accepted = await AstrotypeV2Repository(db).load_self_synthesis(
        user_id=ed.user_id, profile_id=ed.profile_id, edition_id=ed.id
    )
    if not accepted or any(
        ll.SelfRequest(accepted, key, job.policy["prompt"]).input_bytes > job.policy["input_bytes"] for key in runnable
    ):
        return []
    return halted if await _now(db) < job.deadline else []


class Jobs:
    def __init__(self, factory: async_sessionmaker[AsyncSession]) -> None:
        self.factory = factory
        # One worker session only. A new process can recover the advice, not the rejected text.
        self._drafts: dict[tuple[UUID, str, UUID], str] = {}

    async def claim(
        self, eid: UUID, key: str, *, retry_after: UUID | None = None, automatic: bool = False
    ) -> UUID | None:
        async with self.factory.begin() as db:
            ed = await _lock(db, eid)
            if not settings.self_v3_write_enabled or not ed:
                return None
            history = await _history(db, eid)
            job = await _job(db, eid)
            if job.policy["prompt"] == expert.REPAIR and await db.scalar(
                select(SelfPublicationV3.id).filter_by(edition_id=eid)
            ):
                return None
            planned = await db.scalar(select(SelfSynthesisV3.id).where(SelfSynthesisV3.edition_id == eid))
            if planned:
                if key not in five.tasks(job.policy["prompt"], ed.plan):
                    return None
            elif key != five.preparation(
                job.policy["prompt"], {a.chapter_key for a in history if a.status == "succeeded"}
            ):
                return None
            _recover(job, history, await _now(db))
            if awaiting_clearance(history):
                return None
            same = [a for a in history if a.chapter_key == key]
            if any(a.status not in ("failed", "cancelled") for a in same):
                return None
            # A retry authorizes only the last confirmed rejection, never its successor.
            rejected = [a for a in same if a.status == "failed"]
            if rejected:
                previous = rejected[-1]
                decision = previous.usage or {}
                if automatic:
                    # Consume the persisted decision under the same lock as the successor claim.
                    if (
                        (not key and decision.get("action") != "defer")
                        or not previous.intent_at
                        or decision.get("action") not in {"repair", "regenerate", "defer"}
                    ):
                        return None
                    retry_after = previous.lease_token
                if retry_after is None or previous.lease_token != retry_after:
                    return None
            elif retry_after is not None:
                return None
            now = await _now(db)
            if _blocked(job, history, key, now) or _reserved(ed, job, history, key):
                return None
            delays = await _deferred(db, job)
            if None in delays or key in delays:
                _rearm(ed, job, history, delays, now)
                return None
            if sum(a.status in ("running", "unknown") for a in history) >= job.policy["parallel"]:
                return None
            if key in ("", "research", "person", "expert"):
                facts = await db.scalar(select(SelfSnapshotV3.facts).where(SelfSnapshotV3.id == ed.snapshot_id))
                if not facts or not accepts_self_core(facts):
                    job.stop_reason = "birth_time_insufficient_core"
                    return None
            token = uuid4()
            usage = (
                {}
                if key not in ("", "research", "person", "expert", *expert.PROOF_KEYS)
                else {"scope": secrets.token_hex(8)}
            )
            if retry_after:
                usage["predecessor"] = str(retry_after)
            claim = Attempt(
                id=uuid4(),
                edition_id=eid,
                user_id=ed.user_id,
                profile_id=ed.profile_id,
                stage="chapter" if key else "synthesis",
                chapter_key=key,
                number=len(same) + 1,
                status="running",
                lease_token=token,
                usage=usage or None,
                lease_until=min(job.deadline, now + timedelta(seconds=job.policy["lease"])),
            )
            db.add(claim)
            _rearm(ed, job, [*history, claim], delays, now, claiming=True)
            return token

    async def intent(self, eid: UUID, key: str, token: UUID) -> ll.SelfRequest | None:
        async with self.factory.begin() as db:
            await db.execute(text("SET LOCAL synchronous_commit = on"))
            access = await _manual_access(db, eid) if key else None
            ed = await _lock(db, eid)
            if not ed:
                return None
            row = await _owned(db, ed, key, token)
            if not row or row.intent_at:
                return None
            if access is not None:
                manual_job = await _job(db, eid)
                if not access or not await retry_source_current(db, ed, manual_job):
                    manual_job.stop_reason = "retry_unavailable"
                    row.status = "cancelled"
                    return None
            job = await _job(db, eid)
            request = await _request(db, ed, key, job)
            now = await _now(db)
            if not row.lease_until or row.lease_until <= now:
                return None
            history = await _history(db, eid)
            prior = [a for a in history if a.chapter_key == key and a.intent_at is not None]
            if key and len(prior) == 1:
                previous = prior[0]
                usage = previous.usage or {}
                if previous.lease_token and previous.error_code and usage.get("action") == "repair":
                    draft = self._drafts.pop((eid, key, previous.lease_token), None)
                    repair = ll.ChapterRepair(previous.error_code, usage.get("local_ref"), draft)
                    candidate = replace(request, repair=repair)
                    if draft and candidate.input_bytes > job.policy["input_bytes"]:
                        candidate = replace(request, repair=replace(repair, draft=None))
                    if candidate.input_bytes <= job.policy["input_bytes"]:
                        request = candidate
            # Order new intents against shared 429 decisions, never against network I/O.
            await db.execute(text("SELECT pg_advisory_xact_lock_shared(hashtext('self_v3:deepseek:limit'))"))
            delays = await _deferred(db, job)
            if None in delays or key in delays:
                row.status = "cancelled"
                _rearm(ed, job, history, delays, await _now(db))
                return None
            now = await _now(db)
            if not job.stop_reason and request.input_bytes > job.policy["input_bytes"]:
                job.stop_reason = "self_context_exceeded"
            if _blocked(job, history, key, now) or _reserved(ed, job, history, key) or row.lease_until <= now:
                row.status = "cancelled"
                return None
            if not settings.self_v3_write_enabled:
                row.status = "cancelled"
                job.stop_reason = "write_disabled"
                return None
            if request.original_digest:
                row.usage = {**(row.usage or {}), "digest": request.original_digest}
            row.intent_at = now
            # Stop only new sends. Already admitted results can still commit.
            if sum(a.intent_at is not None for a in history) >= job.policy["calls"]:
                job.stop_reason = "calls_exhausted"
            return request

    async def fail(
        self,
        eid: UUID,
        key: str,
        token: UUID,
        *,
        unknown: bool,
        code: str,
        retry_header: str | None = None,
        limit_scope: str | None = None,
        repair: ll.ChapterRepair | None = None,
    ) -> bool:
        async with self.factory.begin() as db:
            await db.execute(text("SET LOCAL synchronous_commit = on"))
            ed = await _lock(db, eid)
            if not ed:
                return False
            row = await _owned(db, ed, key, token)
            if not row or not row.intent_at:
                return False
            _save_usage(row)
            row.status = "unknown" if unknown else "failed"
            row.error_code = "outcome_unknown" if unknown else code
            job = await _job(db, eid)
            history = await _history(db, eid)
            now = await _now(db)
            if unknown:
                action = "reconcile"
            elif code == "provider_auth":
                action = "halt"
                job.stop_reason = job.stop_reason or code
            elif code == "rate_limited":
                action = "defer"
                await db.execute(text("SELECT pg_advisory_xact_lock(hashtext('self_v3:deepseek:limit'))"))
                scope = (limit_scope or "").strip().lower()
                if scope not in {"chapter", "job", "model"}:
                    scope = "provider"
                previous = sum(a.chapter_key == key and a.number < row.number and a.error_code == code for a in history)
                due = _due(now, retry_header, previous)
                row.usage = {**(row.usage or {}), "limit_scope": scope, "not_before": due.isoformat()}
            else:
                action = "regenerate"
            row.usage = {**(row.usage or {}), "action": action}
            if (
                action == "regenerate"
                and key
                and repair
                and repair.code == code
                and sum(a.chapter_key == key and a.intent_at is not None for a in history) == 1
            ):
                row.usage.update(action="repair", local_ref=repair.local_ref)
            if action == "regenerate":
                row.usage["not_before"] = now.isoformat()
            _record_failure_limits(job, history, row, now)
            # Failure and the next delivery must survive the same crash.
            await db.flush()
            _rearm(ed, job, history, await _deferred(db, job), now)
            keep = row.usage["action"] == "repair" and not job.stop_reason and not row.usage.get("stop_reason")
        if keep and repair and repair.draft:
            self._drafts[eid, key, token] = repair.draft
        return True

    async def finish(self, eid: UUID, key: str, token: UUID, result: ll.SelfResult) -> bool:
        async with self.factory.begin() as db:
            ed = await _lock(db, eid)
            if not ed:
                return False
            row = await _owned(db, ed, key, token)
            if not row or not row.intent_at:
                return False
            _save_usage(row)
            row.status = "succeeded"
            await db.flush()
            job = await _job(db, eid)
            if job.policy["prompt"] in expert.PROMPTS:
                req = await _request(db, ed, key, job)
                if (
                    not isinstance(result, expert.Result)
                    or not isinstance(req.source, SelfPacket)
                    or req.original_digest != (row.usage or {}).get("digest")
                ):
                    raise ValueError("wrong_expert_source")
                provenance = expert.validate(
                    ed.snapshot_id, job.policy, req.source, req.research, result, req.proof_answers
                )
                db.add(
                    SelfChapterV3(
                        user_id=ed.user_id,
                        profile_id=ed.profile_id,
                        edition_id=eid,
                        attempt_id=row.id,
                        stage="chapter",
                        chapter_key=key,
                        body=result.body,
                        provenance=provenance,
                    )
                )
            elif isinstance(result, expert.Result):
                raise ValueError("wrong_expert_stage")
            elif isinstance(result, five.Research):
                if not (
                    (key == "research" and job.policy["prompt"] in five.PROMPTS)
                    or (key == "person" and job.policy["prompt"] in five.PERSON_PROMPTS)
                ):
                    raise ValueError("wrong_research_stage")
                packet = (await _request(db, ed, key, job)).source
                if not isinstance(packet, SelfPacket):
                    raise ValueError("wrong_self_source")
                checkpoint_type = SelfPersonV1 if key == "person" else SelfResearchV1
                db.add(
                    checkpoint_type(
                        user_id=ed.user_id,
                        profile_id=ed.profile_id,
                        edition_id=eid,
                        attempt_id=row.id,
                        stage="chapter",
                        chapter_key=key,
                        scope=packet.scope,
                        portrait=five.private(result.portrait, packet),
                    )
                )
            elif isinstance(result, ll.AcceptedSelf):
                request = await _request(db, ed, key, job)
                if (
                    key
                    or result.packet != request.source
                    or (result.five and json.loads(result.synthesis_json)["portrait"] != request.research)
                ):
                    raise ValueError("wrong_self_source")
                await AstrotypeV2Repository(db).save_self_synthesis(
                    user_id=ed.user_id, profile_id=ed.profile_id, edition_id=eid, attempt_id=row.id, accepted=result
                )
            else:
                if not key or result.key != key:
                    raise ValueError("wrong_self_chapter")
                if job.policy["prompt"] in five.PROMPTS:
                    source = (await _request(db, ed, key, job)).source
                    if not isinstance(source, ll.AcceptedSelf):
                        raise ValueError("wrong_self_source")
                    schema = five.pair_schema(job.policy["prompt"])
                    schema.model_validate_json(result.body).checked(key, source.packet)
                db.add(
                    SelfChapterV3(
                        user_id=ed.user_id,
                        profile_id=ed.profile_id,
                        edition_id=eid,
                        attempt_id=row.id,
                        stage="chapter",
                        chapter_key=key,
                        body=result.body,
                        provenance={
                            "snapshot": str(ed.snapshot_id),
                            "plan": ed.plan_version,
                            "prompt": job.policy["prompt"],
                            "model": job.policy["model"],
                        },
                    )
                )
            await db.flush()
            history = await _history(db, eid)
            _rearm(ed, job, history, await _deferred(db, job), await _now(db))
            # Arm publication in the last chapter commit, including a success
            # on the very last allowed send. This is not proof of completeness.
            if (
                key
                # Rollback can restore the exact predecessor pinned by a stale job.
                # Preserve the final in-flight result without reviving its rejected switch.
                and not (isinstance(result, expert.Result) and result.pending and job.stop_reason != "calls_exhausted")
                and job.stop_reason != "publication_rejected"
                and "publication" in job.policy
                and set(five.tasks(job.policy["prompt"], ed.plan))
                <= {a.chapter_key for a in history if a.status == "succeeded"}
            ):
                enabled = settings.self_v3_write_enabled and await self_mode(db) in {"legacy", "v3_only"}
                job.stop_reason = "publication_pending" if enabled else "publication_rejected"
                if enabled and job.policy.get("editor") == "self_edit_v1":
                    from app.modules.astrotype_v2.self_edit_stage import checkpoint

                    await checkpoint(db, ed, job)
                job.dispatch_token = job.dispatch_until = job.dispatched_at = None
            if not row.lease_until or row.lease_until <= await _now(db):
                await db.rollback()
                return False
            return True

    async def publish(self, eid: UUID) -> None:
        from app.modules.astrotype_v2.self_publication import publish_self

        await publish_self(self.factory, eid)

    async def prepare(
        self, eid: UUID, *, prompt: str | None = None, snapshot_id: UUID | None = None
    ) -> tuple[dict[str, Any], tuple[str, ...]]:
        """Return only work whose predecessors are durably accepted, never in-memory output."""
        async with self.factory.begin() as db:
            ed = await _lock(db, eid)
            if not ed:
                raise ValueError("missing_self_edition")
            job = await _job(db, eid)
            policy = dict(job.policy)
            if (prompt is not None and prompt != policy["prompt"]) or (
                snapshot_id is not None and snapshot_id != ed.snapshot_id
            ):
                raise ValueError("incompatible_self_retry")
            history = await _history(db, eid)
            _recover(job, history, await _now(db))
            if job.stop_reason or awaiting_clearance(history):
                return policy, ()
            if policy["prompt"] == expert.REPAIR and await db.scalar(
                select(SelfPublicationV3.id).filter_by(edition_id=eid)
            ):
                return policy, ()
            accepted = (
                None
                if policy["prompt"] in expert.PROMPTS
                else await AstrotypeV2Repository(db).load_self_synthesis(
                    user_id=ed.user_id, profile_id=ed.profile_id, edition_id=eid
                )
            )
            done = set(await db.scalars(select(SelfChapterV3.chapter_key).where(SelfChapterV3.edition_id == eid)))
            frozen = {a.chapter_key for a in history if a.status in ("running", "unknown", "pending")}
            keys = (
                five.tasks(policy["prompt"], accepted.plan.keys)
                if accepted
                else (five.preparation(policy["prompt"], {a.chapter_key for a in history if a.status == "succeeded"}),)
            )
            now = await _now(db)
            eligible = [k for k in keys if k not in done and k not in frozen and not _blocked(job, history, k, now)]
            delayed = await _deferred(db, job)
            _rearm(ed, job, history, delayed, now, inspecting=True)
            if not eligible or None in delayed:
                return policy, ()
            missing = [k for k in eligible if k not in delayed]
            started = {a.chapter_key for a in history if a.intent_at is not None}
            return policy, tuple(sorted(missing, key=started.__contains__))
