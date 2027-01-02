# ruff: noqa: RUF001
"""One real worker delivery fence, disposable PostgreSQL, intercepted HTTP."""

import asyncio
import json
from datetime import UTC, datetime, timedelta
from typing import Any
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import pytest
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.modules.analytics.models import BusinessEvent
from app.modules.astrotype_v2.models import NatalChart
from app.modules.career import models
from app.modules.career.api_runtime import build_generation_status_payload, build_progressive_report_payload
from app.modules.career.questionnaire import questionnaire_answers_hash
from app.modules.career.repository import CareerRepository
from tests.conftest import test_session_factory as sessions
from tests.integration.test_career_resume import resume_profile as resume_profile
from tests.unit.test_career.test_e19_s15_packet import answers, source
from workers.tasks import career as worker

TEXT = "# Выбор\n\n## Работа\n\nВы аналитки."
FIX = dict(block_id=3, original="аналитки", replacement="аналитик", reason="typo")


async def load(db: AsyncSession, gid: UUID) -> models.CareerGeneration:
    return (await db.scalars(select(models.CareerGeneration).filter_by(generation_id=gid))).one()


async def deliver(gid: UUID) -> dict[str, Any]:
    return await worker._generate_career_report_async(generation_id=gid, section_keys=[])


@pytest.fixture
async def job(
    resume_profile: models.CareerProfile,
    db_session: AsyncSession,
    monkeypatch: pytest.MonkeyPatch,
    request: pytest.FixtureRequest,
) -> UUID:
    global_mode = getattr(request, "param", None) == "all"
    profile = resume_profile
    db = db_session
    monkeypatch.setattr(worker, "async_session_factory", sessions)
    for key, value in dict(
        CAREER_EXPERT_ENABLED=True,
        CAREER_EXPERT_ALL_USERS=global_mode,
        CAREER_EXPERT_USER_IDS=frozenset() if global_mode else frozenset({profile.user_id}),
        LLM_ENABLED=True,
        LLM_PROVIDER="deepseek",
        LLM_API_KEY="offline",
        LLM_MODEL="stub",
        BUSINESS_MONITORING_ENABLED=True,
    ).items():
        monkeypatch.setattr(settings, key, value)
    chart, facts, houses = await source()
    saved = await db.get(NatalChart, profile.chart_id)
    assert saved
    saved.calculation_payload = chart.calculation_payload
    for fact in facts:
        fact.chart_id = profile.chart_id
        db.add(fact)
    for house in houses:
        house.chart_id = profile.chart_id
        db.add(house)
    form = answers()
    question = (await db.scalars(select(models.CareerQuestionnaireSession))).one()
    question.answers_hash = questionnaire_answers_hash(form)
    for k, v in form.model_dump(mode="json", exclude_none=True).items():
        db.add(
            models.CareerAnswer(
                chart_id=profile.chart_id,
                questionnaire_session_id=question.id,
                question_key=k,
                answer={"value": v},
                answer_version="test",
            )
        )
    old = models.CareerReport(
        career_profile_id=profile.id,
        chart_id=profile.chart_id,
        generation_id=uuid4(),
        idempotency_key="archive",
        version=1,
        status="ready",
        scoring_version="old",
        reference_version="old",
        questionnaire_version="old",
        prompt_version="old",
        assembled_payload={"legacy": True},
    )
    db.add(old)
    await db.flush()
    made = await CareerRepository(db).resume_or_create_generation(
        profile=profile, user_id=profile.user_id, idempotency_key="first", questionnaire=question
    )
    await db.commit()
    return made.generation.generation_id


async def test_removed_canary_member_cannot_dispatch(job: UUID, monkeypatch: pytest.MonkeyPatch) -> None:
    send = Mock(side_effect=AssertionError("unexpected HTTP"))
    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    monkeypatch.setattr(settings, "CAREER_EXPERT_USER_IDS", frozenset({uuid4()}))
    await deliver(job)
    await deliver(job)
    send.assert_not_called()
    async with sessions() as reader:
        g = await load(reader, job)
        assert g.status == "failed" and not g.report_id and not g.pending_publication


@pytest.mark.parametrize("cohort", ["empty", "other", "disabled"])
async def test_canary_preserves_standard_order_on_replay(
    resume_profile: models.CareerProfile, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, cohort: str
) -> None:
    monkeypatch.setattr(settings, "CAREER_EXPERT_ALL_USERS", cohort == "disabled")
    owner = resume_profile.user_id
    monkeypatch.setattr(settings, "CAREER_EXPERT_ENABLED", cohort != "disabled")
    monkeypatch.setattr(settings, "CAREER_EXPERT_USER_IDS", frozenset())
    if cohort != "empty":
        member = owner if cohort == "disabled" else uuid4()
        monkeypatch.setattr(settings, "CAREER_EXPERT_USER_IDS", frozenset({member}))
    question = (await db_session.scalars(select(models.CareerQuestionnaireSession))).one()
    repository = CareerRepository(db_session)
    order = await repository.resume_or_create_generation(
        profile=resume_profile, user_id=owner, idempotency_key="outside", questionnaire=question
    )
    assert order.created and not order.generation.pending_publication
    await db_session.commit()
    monkeypatch.setattr(settings, "CAREER_EXPERT_ENABLED", True)
    monkeypatch.setattr(settings, "CAREER_EXPERT_USER_IDS", frozenset({owner}))
    replay = await repository.resume_or_create_generation(
        profile=resume_profile, user_id=owner, idempotency_key="outside", questionnaire=question
    )
    assert not replay.created and replay.generation.generation_id == order.generation.generation_id
    assert not replay.generation.pending_publication


@pytest.mark.parametrize("job", ["canary", "all"], indirect=True)
@pytest.mark.parametrize("mode", ["resume", "unknown", "race", "outbox", "lost", "disabled", "proof_timeout", "repair"])
async def test_publication(job: UUID, monkeypatch: pytest.MonkeyPatch, mode: str) -> None:
    calls: list[str] = []
    entered = asyncio.Event()
    release = asyncio.Event()

    async def send(_self: object, request: httpx.Request) -> httpx.Response:
        req = json.loads(request.content)
        stage = "author" if "response_format" not in req else "proof" if len(calls) == 1 else "proof_retry1"
        calls.append(stage)
        async with sessions() as reader:
            g = await load(reader, job)
            assert g.pending_publication and g.pending_publication["intent"] == stage
            assert not g.report_id and g.status == "generating_sections"
            public = build_generation_status_payload(generation=g, report=None, segments=[])
            assert "аналитки" not in str(public) and "Наставничество" not in str(public)
        if stage == "author":
            if mode == "race":
                entered.set()
                await asyncio.wait_for(release.wait(), 10)
            if mode == "unknown":
                raise httpx.ReadTimeout("lost")
            if mode == "lost":
                raise asyncio.CancelledError
            body = TEXT
        else:
            assert "Наставничество" not in str(req)
            if mode == "proof_timeout":
                raise httpx.ReadTimeout("lost")
            changes = [FIX]
            if mode == "repair":
                if stage == "proof":
                    changes.append(dict(FIX, original="Вы", replacement="Замените"))
                else:
                    assert json.loads(req["messages"][1]["content"])["locked"] == [FIX]
                    changes = []
            body = json.dumps(dict(version="proof_v2", corrections=changes, title_hint=None))
        return httpx.Response(
            200, json={"choices": [{"message": {"content": body}, "finish_reason": "stop"}]}, request=request
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    if mode == "disabled":
        monkeypatch.setattr(settings, "CAREER_EXPERT_ENABLED", False)
    if mode == "resume":
        from app.modules.career import expert_job

        with monkeypatch.context() as mp:

            def stop(*args: object, **kwargs: object) -> None:
                raise asyncio.CancelledError

            mp.setattr(expert_job, "prepare", stop)
            with pytest.raises(asyncio.CancelledError):
                await deliver(job)
        async with sessions() as reader:
            g = await load(reader, job)
            assert g.pending_publication and g.pending_publication["original"] == TEXT and not g.report_id
        assert calls == ["author"]
    elif mode == "lost":
        with pytest.raises(asyncio.CancelledError):
            await deliver(job)
        async with sessions() as db:
            (await load(db, job)).updated_at = datetime.now(UTC) - timedelta(days=1)
            await db.commit()
        assert await worker._reconcile_career_publications() == 1
    elif mode == "race":
        task = asyncio.create_task(deliver(job))
        await asyncio.wait_for(entered.wait(), 10)
        other = asyncio.create_task(deliver(job))
        try:
            async with sessions() as observer, asyncio.timeout(8):
                from sqlalchemy import text

                while not await observer.scalar(  # noqa: ASYNC110 - observe the PostgreSQL waiter
                    text(
                        "select exists(select 1 from pg_locks where locktype='advisory' "
                        "and not granted and database=(select oid from pg_database "
                        "where datname=current_database()))"
                    )
                ):
                    await asyncio.sleep(0.01)
            assert calls == ["author"]
        finally:
            release.set()
            await asyncio.wait_for(asyncio.gather(task, other), 15)
    elif mode == "outbox":
        with monkeypatch.context() as mp:

            async def fail(*args: object, **kwargs: object) -> None:
                raise RuntimeError("no event")

            mp.setattr(worker, "emit_career_terminal", fail)
            with pytest.raises(RuntimeError, match="no event"):
                await deliver(job)
        async with sessions() as db:
            assert not (await load(db, job)).report_id
            assert not await CareerRepository(db).get_report_by_generation_id(job)
        assert await worker._reconcile_career_publications() == 1
    await deliver(job)
    await deliver(job)
    async with sessions() as db:
        g = await load(db, job)
        archived = (await db.scalars(select(models.CareerReport).filter_by(version=1))).one()
        assert archived.assembled_payload == {"legacy": True}
        reports = (await db.scalars(select(models.CareerReport).filter_by(generation_id=job))).all()
        assert g.pending_publication is None
        if mode in {"unknown", "lost", "disabled", "proof_timeout"}:
            assert not reports and g.status == "failed"
            assert calls == ({"disabled": [], "proof_timeout": ["author", "proof"]}.get(mode, ["author"]))
            if mode != "disabled":
                assert g.diagnostics["error"] == "outcome_unknown"
            return
        assert calls == ["author", "proof"] + (["proof_retry1"] if mode == "repair" else [])
        (report,) = reports
        assert report.id == g.report_id and report.version == 2 and report.status == g.status == "ready"
        assert report.narrative_payload["original"] == TEXT
        data = build_progressive_report_payload(report=report, segments=[])
        assert data["assembled_payload"]["blocks"][2]["text"] == "Вы аналитик."
        assert "аналитки" not in str(data)
        assert await db.scalar(select(func.count()).select_from(BusinessEvent).filter_by(entity_id=report.id)) == 1


@pytest.mark.parametrize("stage", ["queued", "saved"])
async def test_delivery_gap(job: UUID, stage: str, monkeypatch: pytest.MonkeyPatch) -> None:
    delay = Mock()
    delay.return_value.id = "redispatched"
    monkeypatch.setattr(worker.generate_career_report, "delay", delay)
    async with sessions() as db:
        g = await load(db, job)
        if stage == "saved":
            g.status = "generating_sections"
            g.pending_publication = dict(g.pending_publication or {}, original=TEXT, packet=[])
        g.updated_at = datetime.now(UTC) - timedelta(days=1)
        await db.commit()
    for _ in range(2):
        await worker._reconcile_career_publications()
    delay.assert_called_once_with(generation_id=str(job), section_keys=[])
    async with sessions() as db:
        g = await load(db, job)
        assert g.pending_publication and g.celery_task_id == "redispatched"
        assert g.updated_at > datetime.now(UTC) - timedelta(minutes=2)


@pytest.mark.parametrize("fault", ["versions", "bad_answer", "owner"])
async def test_checkpoint_invalid(job: UUID, fault: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.career.expert_author import Manuscript
    from app.modules.career.expert_document import prepare

    monkeypatch.setattr(
        httpx.AsyncHTTPTransport, "handle_async_request", Mock(side_effect=AssertionError("unexpected HTTP"))
    )
    from app.modules.users.models import User

    delay = Mock()
    monkeypatch.setattr(worker.generate_career_report, "delay", delay)
    async with sessions() as db:
        g = await load(db, job)
        j = dict(g.pending_publication or {})
        if fault == "versions":
            j["versions"] = ["unsupported"]
        else:
            g.status = "generating_sections"
            digest = prepare(Manuscript(body=TEXT), (), calls=4).digest
            if fault == "owner":
                user = await db.get(User, g.user_id)
                assert user
                user.is_active = False
            else:
                digest = "different_original"
            raw = json.dumps(dict(version="proof_v2", corrections=[], title_hint=None))
            j.update(original=TEXT, packet=[], answers=[dict(digest=digest, raw=raw, finish="stop")])
        g.pending_publication = j
        g.updated_at = datetime.now(UTC) - timedelta(days=1)
        await db.commit()
    if fault == "versions":
        await deliver(job)
    else:
        assert await worker._reconcile_career_publications() == 1
    assert await worker._reconcile_career_publications() == 0
    delay.assert_not_called()
    async with sessions() as db:
        g = await load(db, job)
        assert g.status == "failed" and g.pending_publication is None and not g.report_id
        assert (
            await db.scalar(
                select(func.count()).select_from(BusinessEvent).filter_by(entity_id=job, event_type="report_failed")
            )
            == 1
        )
