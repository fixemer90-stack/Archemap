"""Protected E27 routes."""

from collections.abc import Callable, Coroutine
from datetime import datetime, time, timedelta
from typing import Annotated, Any
from uuid import UUID
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, Header, HTTPException, Query, Request, Response
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.config import settings
from app.dependencies import get_current_user, get_db
from app.modules.tarot import context, dispatch, journal, repository, retry, schemas, service
from app.modules.tarot.models import TarotAttempt, TarotJournal, TarotReading
from app.modules.tarot.projection import NatalProjectionError

_MSK = ZoneInfo("Europe/Moscow")
_CACHE = {"Cache-Control": "private, no-store"}
_SESSION_COOKIES = {"access_token", "astrotype_token", "refresh_token", "astrotype_refresh_token"}
_FAILURES = {"queue_timeout", "provider_error", "invalid_output", "outcome_unknown", "source_unavailable"}


def _problem(status: int, code: str, *, profile_id: UUID | None = None) -> HTTPException:
    body = schemas.ErrorDetail(code=code, profile_id=profile_id)
    return HTTPException(status, detail=body.model_dump(mode="json", exclude_none=True))


def _guard_mutation(request: Request) -> None:
    origin = request.headers.getlist("origin")
    if len(origin) > 1 or (origin and (origin[0] == "null" or origin[0] not in settings.ALLOWED_ORIGINS)):
        raise _problem(403, "invalid_origin")
    if request.headers.get("sec-fetch-site") == "cross-site":
        raise _problem(403, "invalid_origin")
    if _SESSION_COOKIES.intersection(request.cookies) and not origin:
        raise _problem(403, "invalid_origin")
    if request.headers.get("content-type", "").split(";", 1)[0].strip().lower() != "application/json":
        raise _problem(422, "invalid_input")


class TarotRoute(APIRoute):
    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        original = super().get_route_handler()

        async def handler(request: Request) -> Response:
            try:
                if not settings.TAROT_ENABLED:
                    raise _problem(404, "not_found")
                if request.method not in {"GET", "HEAD", "OPTIONS"}:
                    _guard_mutation(request)
                response = await original(request)
            except RequestValidationError:
                response = JSONResponse({"detail": {"code": "invalid_input"}}, status_code=422)
            except StarletteHTTPException as exc:
                if exc.status_code == 400 and isinstance(exc.__cause__, UnicodeDecodeError):
                    response = JSONResponse({"detail": {"code": "invalid_input"}}, status_code=422)
                elif isinstance(exc, HTTPException):
                    response = JSONResponse({"detail": exc.detail}, status_code=exc.status_code, headers=exc.headers)
                else:
                    raise
            except service.AdmissionError as exc:
                response = JSONResponse(
                    {"detail": exc.detail.model_dump(mode="json", exclude_none=True)}, status_code=exc.status
                )
            except SQLAlchemyError:
                # Avoid emitting driver diagnostics that can contain stored questions or birth data.
                response = JSONResponse({"detail": {"code": "storage_unavailable"}}, status_code=503)
            response.headers.update(_CACHE)
            return response

        return handler


router = APIRouter(
    prefix="/tarot",
    tags=["tarot"],
    route_class=TarotRoute,
    responses={code: {"model": schemas.TarotError} for code in (404, 409, 422, 503)},
)
Owner = Annotated[UUID, Depends(get_current_user)]
DB = Annotated[AsyncSession, Depends(get_db)]
Key = Annotated[UUID, Header(alias="Idempotency-Key")]


@router.get("/overview", response_model=schemas.Overview)
async def overview(db: DB, owner: Owner) -> schemas.Overview:
    now = await repository.clock(db)
    day = now.astimezone(_MSK).date()
    profiles = await repository.owner_profiles(db, owner)
    status: schemas.ProfileStatus
    if not profiles:
        status = "complete"
    elif len(profiles) > 1:
        status = "select"
    else:
        status = "ready" if await context.resolved_context(db, profiles[0]) is not None else "confirm"
    current = dict(
        (
            await db.execute(
                select(TarotReading.kind, TarotReading.id).where(
                    TarotReading.user_id == owner, TarotReading.day_msk == day
                )
            )
        )
        .tuples()
        .all()
    )
    return schemas.Overview(
        generation_enabled=service.generation_enabled(),
        server_now=now,
        day_msk=day,
        resets_at=datetime.combine(day + timedelta(days=1), time(), tzinfo=_MSK),
        profile_status=status,
        profiles=[schemas.ProfileOption(id=p.id, label=p.name) for p in profiles],
        question_id=current.get("question"),
        daily_id=current.get("daily"),
    )


@router.get("/journal", response_model=schemas.JournalPage)
async def list_journal(
    db: DB,
    owner: Owner,
    query: Annotated[schemas.JournalQuery, Query()],
) -> schemas.JournalPage:
    try:
        return await journal.page(db, owner, query.filter, query.limit, query.cursor)
    except journal.InvalidCursorError:
        raise _problem(422, "invalid_input") from None


@router.get("/readings/{reading_id}", response_model=schemas.Reading)
async def read_reading(reading_id: UUID, db: DB, owner: Owner) -> schemas.Reading:
    result = await repository.owned_reading(db, owner, reading_id)
    if result is None:
        raise _problem(404, "not_found")
    return _reading(*result)


@router.patch("/readings/{reading_id}/journal", response_model=schemas.Journal)
async def update_journal(reading_id: UUID, payload: schemas.JournalPatch, db: DB, owner: Owner) -> schemas.Journal:
    try:
        result = await journal.revise(db, owner, reading_id, payload)
        if result is None:
            raise _problem(404, "not_found")
        await db.commit()
    except journal.RevisionConflictError:
        await db.rollback()
        raise _problem(409, "revision_conflict") from None
    except Exception:
        await db.rollback()
        raise
    return result


def _reading(row: TarotReading, journal: TarotJournal, attempt: TarotAttempt) -> schemas.Reading:
    failure = None
    if row.state == "failed":
        code = attempt.error_code if attempt.error_code in _FAILURES else "provider_error"
        failure = {"code": code, "retry_after": retry.retry_after(row, attempt)}
    return schemas.Reading.model_validate(
        {
            "id": row.id,
            "kind": row.kind,
            "spread": row.spread,
            "question": row.question,
            "day_msk": row.day_msk,
            "created_at": row.created_at,
            "cards": schemas.public_cards(row.cards),
            "state": row.state,
            "attempt": row.active_no,
            "body": row.body,
            "failure": failure,
            "journal": {"revision": journal.revision, "note": journal.note, "favorite": journal.favorite},
        }
    )


async def _admit(
    payload: schemas.Create | schemas.Daily, key: UUID, db: DB, owner: Owner, response: Response
) -> schemas.Reading:
    try:
        result, created = await service.admit(db, owner, key, payload)
        reading = _reading(*result)
        attempt_id = result[2].id
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    if created:
        dispatch.enqueue(attempt_id)
    response.status_code = 202 if created else 200
    return reading


@router.post(
    "/readings",
    response_model=schemas.Reading,
    status_code=202,
    responses={200: {"model": schemas.Reading}, 429: {"model": schemas.TarotError}},
)
async def create_reading(
    payload: schemas.Create, key: Key, db: DB, owner: Owner, response: Response
) -> schemas.Reading:
    return await _admit(payload, key, db, owner, response)


@router.post("/daily", response_model=schemas.Reading, status_code=202, responses={200: {"model": schemas.Reading}})
async def create_daily(payload: schemas.Daily, key: Key, db: DB, owner: Owner, response: Response) -> schemas.Reading:
    return await _admit(payload, key, db, owner, response)


@router.post(
    "/readings/{reading_id}/retry",
    response_model=schemas.Reading,
    status_code=202,
    responses={200: {"model": schemas.Reading}, 429: {"model": schemas.TarotError}},
)
async def retry_interpretation(
    reading_id: UUID,
    payload: schemas.Retry,
    key: Key,
    db: DB,
    owner: Owner,
    response: Response,
) -> schemas.Reading:
    try:
        result, created = await retry.retry_reading(db, owner, reading_id, key, payload.expected_attempt)
        reading = _reading(*result)
        attempt_id = result[2].id
        await db.commit()
    except Exception:
        await db.rollback()
        raise
    if created:
        dispatch.enqueue(attempt_id)
    response.status_code = 202 if created else 200
    return reading


@router.post("/context/confirm", response_model=schemas.Confirmed)
async def confirm(payload: schemas.Confirm, db: DB, owner: Owner) -> schemas.Confirmed:
    try:
        if not await context.confirm_context(db, owner, payload.profile_id):
            raise _problem(404, "not_found")
        # Do not let request-scoped teardown commit only after the response is sent.
        await db.commit()
    except context.ContextUnavailableError:
        raise _problem(503, "generation_unavailable") from None
    except NatalProjectionError:
        raise _problem(422, "invalid_profile", profile_id=payload.profile_id) from None
    return schemas.Confirmed(profile_id=payload.profile_id)
