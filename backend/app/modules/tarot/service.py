"""Atomic admission, without calling a broker or a model in the request."""

from datetime import date, datetime, time, timedelta
from hashlib import sha256
from uuid import UUID, uuid4
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.modules.profiles.models import PersonProfile
from app.modules.tarot import context, repository, schemas
from app.modules.tarot.deck import DECK_VERSION
from app.modules.tarot.draw import DRAW_VERSION, draw
from app.modules.tarot.guidebook import GUIDEBOOK_VERSION, GuidebookUnavailableError, canonical_json_bytes
from app.modules.tarot.models import TarotAttempt, TarotJournal, TarotReading, TarotRequest
from app.modules.tarot.projection import NatalProjectionError
from app.modules.tarot.prompts import PROMPT_VERSION, TarotMessages, TarotPromptError, build_saved_messages
from app.modules.users.models import User

MSK = ZoneInfo("Europe/Moscow")
CONTEXT_VERSION = "tarot-natal-v1"


def fingerprint_input(messages: TarotMessages, version: str, resource_digest: str, prompt_version: str) -> bytes:
    return sha256(
        canonical_json_bytes(
            {
                "guidebook_version": version,
                "resource_sha256": resource_digest,
                "prompt_version": prompt_version,
                "system": messages.system,
                "user": messages.user,
            }
        )
    ).digest()


class AdmissionError(Exception):
    def __init__(self, status: int, code: str, **fields: object) -> None:
        super().__init__(code)
        self.status = status
        self.detail = schemas.ErrorDetail.model_validate({"code": code, **fields})


def resets_at(day: date) -> datetime:
    return datetime.combine(day + timedelta(days=1), time(), tzinfo=MSK)


def generation_enabled() -> bool:
    return bool(
        settings.TAROT_ENABLED
        and settings.TAROT_GENERATION_ENABLED
        and settings.LLM_ENABLED
        and settings.LLM_PROVIDER in {"deepseek", "openrouter"}
        and settings.LLM_API_KEY.strip()
        and settings.LLM_MODEL.strip()
        and settings.TAROT_GUIDEBOOK_RESOURCE_SHA256
    )


async def _required_profile(db: AsyncSession, owner: UUID, profile_id: UUID | None) -> PersonProfile:
    if profile_id is None:
        profiles = await repository.owner_profiles(db, owner)
        if not profiles:
            raise AdmissionError(409, "profile_required", action="complete")
        if len(profiles) != 1:
            raise AdmissionError(409, "profile_required", action="select")
        profile_id = profiles[0].id
    profile = await db.scalar(
        select(PersonProfile)
        .where(PersonProfile.id == profile_id, PersonProfile.user_id == owner)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if profile is None:
        raise AdmissionError(404, "not_found")
    return profile


async def _latest_exact_repeat_id(db: AsyncSession, owner: UUID, raw: bytes, digest: bytes) -> UUID | None:
    candidates = await db.execute(
        select(TarotReading.id, TarotReading.question)
        .where(
            TarotReading.user_id == owner,
            TarotReading.kind == "question",
            TarotReading.question_digest == digest,
        )
        .order_by(TarotReading.created_at.desc(), TarotReading.id.desc())
    )
    for reading_id, question in candidates.tuples():
        if question is not None and question.encode() == raw:
            return reading_id
    return None


async def _repeat_guard(db: AsyncSession, owner: UUID, question: str, repeat_of: UUID | None) -> bytes:
    raw = question.encode()
    digest = sha256(raw).digest()
    previous_id = await _latest_exact_repeat_id(db, owner, raw, digest)
    if previous_id is not None and repeat_of != previous_id:
        raise AdmissionError(409, "repeat_question", previous_id=previous_id)
    if previous_id is None and repeat_of is not None:
        raise AdmissionError(409, "repeat_stale")
    return digest


async def _existing(db: AsyncSession, owner: UUID, reading_id: UUID) -> tuple[TarotReading, TarotJournal, TarotAttempt]:
    found = await repository.owned_reading(db, owner, reading_id)
    if found is None:
        raise AdmissionError(503, "storage_unavailable")
    return found


async def admit(
    db: AsyncSession,
    owner: UUID,
    key: UUID,
    payload: schemas.Create | schemas.Daily,
) -> tuple[tuple[TarotReading, TarotJournal, TarotAttempt], bool]:
    kind = "question" if isinstance(payload, schemas.Create) else "daily"
    fingerprint = sha256(canonical_json_bytes({"operation": kind, "input": payload.model_dump(mode="json")})).digest()
    await _lock_owner(db, owner)
    replay = await _replay(db, owner, key, kind, fingerprint)
    if replay is not None:
        return replay, False
    now = await repository.clock(db)
    try:
        result = await _admit_slot(db, owner, key, payload, kind, fingerprint, now)
        await db.flush()
        return result
    except IntegrityError as exc:
        # asyncpg exposes constraint diagnostics on the original driver exception.
        cause = exc.orig.__cause__ if exc.orig is not None else None
        constraint = getattr(cause, "constraint_name", None)
        if getattr(cause, "sqlstate", None) != "23505" or constraint not in {
            "uq_tarot_readings_daily_slot",
            "tarot_requests_pkey",
        }:
            raise
        await db.rollback()
        await _lock_owner(db, owner)
        replay = await _replay(db, owner, key, kind, fingerprint)
        if replay is not None:
            return replay, False
        if constraint != "uq_tarot_readings_daily_slot":
            raise
        # Never redraw, cross midnight or consume a second slot during recovery.
        return await _admit_slot(db, owner, key, payload, kind, fingerprint, now, recover=True)


async def _lock_owner(db: AsyncSession, owner: UUID) -> None:
    locked = await db.scalar(
        select(User.id).where(User.id == owner, User.is_active, User.is_verified).with_for_update()
    )
    if locked is None:
        raise AdmissionError(401, "not_authenticated")


async def _replay(
    db: AsyncSession, owner: UUID, key: UUID, kind: str, fingerprint: bytes
) -> tuple[TarotReading, TarotJournal, TarotAttempt] | None:
    request = await db.get(TarotRequest, (owner, key))
    if request is not None:
        if request.operation != kind or request.payload_digest != fingerprint:
            raise AdmissionError(409, "key_conflict")
        return await _existing(db, owner, request.reading_id)

    return None


async def _admit_slot(
    db: AsyncSession,
    owner: UUID,
    key: UUID,
    payload: schemas.Create | schemas.Daily,
    kind: str,
    fingerprint: bytes,
    now: datetime,
    *,
    recover: bool = False,
) -> tuple[tuple[TarotReading, TarotJournal, TarotAttempt], bool]:
    day = now.astimezone(MSK).date()
    current = await db.scalar(
        select(TarotReading).where(
            TarotReading.user_id == owner,
            TarotReading.kind == kind,
            TarotReading.day_msk == day,
        )
    )
    if kind == "daily" and current is not None:
        db.add(
            TarotRequest(
                user_id=owner,
                request_key=key,
                operation=kind,
                payload_digest=fingerprint,
                reading_id=current.id,
                accepted_no=current.active_no,
                created_at=now,
            )
        )
        return await _existing(db, owner, current.id), False

    if recover and current is None:
        raise AdmissionError(503, "storage_unavailable")
    profile = await _required_profile(db, owner, payload.profile_id)
    natal = await context.resolved_context(db, profile)
    if natal is None:
        try:
            natal = await context.rebuild_context(db, profile)
        except NatalProjectionError:
            raise AdmissionError(409, "profile_required", action="complete", profile_id=profile.id) from None
        except context.ContextUnavailableError:
            raise AdmissionError(503, "generation_unavailable") from None

    question = payload.question if isinstance(payload, schemas.Create) else None
    spread = payload.spread if isinstance(payload, schemas.Create) else "daily"
    question_digest = (
        await _repeat_guard(db, owner, payload.question, payload.repeat_of)
        if isinstance(payload, schemas.Create)
        else None
    )
    if current is not None:
        raise AdmissionError(429, "daily_limit", resets_at=resets_at(day), reading_id=current.id)
    if not generation_enabled():
        raise AdmissionError(503, "generation_unavailable")

    reading_id, guide_digest = uuid4(), settings.TAROT_GUIDEBOOK_RESOURCE_SHA256
    cards = draw(reading_id, spread)
    try:
        messages = build_saved_messages(
            spread=spread,
            question=question,
            cards=cards,
            natal=natal,
            guidebook_version=GUIDEBOOK_VERSION,
            resource_sha256=guide_digest,
            prompt_version=PROMPT_VERSION,
        )
    except (GuidebookUnavailableError, TarotPromptError):
        raise AdmissionError(503, "generation_unavailable") from None
    input_digest = fingerprint_input(messages, GUIDEBOOK_VERSION, guide_digest, PROMPT_VERSION)
    reading = TarotReading(
        id=reading_id,
        user_id=owner,
        kind=kind,
        day_msk=day,
        spread=spread,
        question=question,
        question_digest=question_digest,
        deck_version=DECK_VERSION,
        draw_version=DRAW_VERSION,
        cards=cards,
        natal=natal,
        context_version=CONTEXT_VERSION,
        guidebook_version=GUIDEBOOK_VERSION,
        resource_sha256=guide_digest,
        prompt_version=PROMPT_VERSION,
        provider=settings.LLM_PROVIDER,
        model=settings.LLM_MODEL,
        state="queued",
        active_no=1,
        input_digest=input_digest,
        created_at=now,
        updated_at=now,
    )
    db.add(reading)
    await db.flush()
    attempt = TarotAttempt(
        reading_id=reading_id, no=1, state="queued", next_enqueue_at=now, input_digest=input_digest, created_at=now
    )
    journal = TarotJournal(reading_id=reading_id, updated_at=now)
    db.add_all(
        [
            journal,
            attempt,
            TarotRequest(
                user_id=owner,
                request_key=key,
                operation=kind,
                payload_digest=fingerprint,
                reading_id=reading_id,
                accepted_no=1,
                created_at=now,
            ),
        ]
    )
    return (reading, journal, attempt), True
