"""Private Career checkpoints. Caller owns the existing per-generation session fence."""

from __future__ import annotations

from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession

from app.config import settings
from app.modules.astrotype_v2.models import NatalChart, NatalFact, NatalHouse
from app.modules.career import models
from app.modules.career.expert_author import PROMPT_VERSION, Incomplete, Manuscript, send_frozen_author
from app.modules.career.expert_document import VERSION, ProofAnswer, prepare
from app.modules.career.expert_input import INPUT_VERSION, build_career_expert_messages
from app.modules.career.questionnaire import (
    QUESTIONNAIRE_VERSION,
    CareerQuestionnaireCompleted,
    questionnaire_answers_hash,
)
from app.modules.career.repository import CareerRepository
from app.modules.llm.exceptions import LLMError
from app.modules.llm.provider import get_llm_provider
from app.modules.llm.providers.deepseek import DeepSeekProvider
from app.modules.profiles.models import PersonProfile
from app.modules.users.models import User


class Journal(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, hide_input_in_errors=True)
    contract: Literal["career_expert_job_v1"]
    target: list[str]
    versions: list[str]
    model: str
    provider: str
    calls: int = Field(ge=2, le=4)
    packet: list[dict[str, str]] = Field(repr=False)
    original: str | None = Field(default=None, repr=False)
    answers: list[dict[str, str]] = Field(default_factory=list, repr=False)
    intent: str | None = None
    error: str | None = None


def _target(g: models.CareerGeneration) -> list[str]:
    return [str(i) for i in (g.generation_id, g.user_id, g.career_profile_id, g.chart_id)]


def _versions() -> list[str]:
    return [QUESTIONNAIRE_VERSION, INPUT_VERSION, PROMPT_VERSION, VERSION, "self_md_v2", "proof_v2"]


async def _owned(db: AsyncSession, g: models.CareerGeneration) -> NatalChart:
    chart = await db.scalar(
        select(NatalChart)
        .join(PersonProfile, NatalChart.profile_id == PersonProfile.id)
        .join(User, PersonProfile.user_id == User.id)
        .join(models.CareerProfile, models.CareerProfile.profile_id == PersonProfile.id)
        .where(
            User.id == g.user_id,
            User.is_active.is_(True),
            User.is_verified.is_(True),
            NatalChart.id == g.chart_id,
            NatalChart.user_id == g.user_id,
            models.CareerProfile.id == g.career_profile_id,
            models.CareerProfile.chart_id == g.chart_id,
            models.CareerProfile.user_id == g.user_id,
        )
    )
    if chart is None:
        raise ValueError("career_owner_changed")
    return chart


async def freeze(
    repo: CareerRepository, g: models.CareerGeneration, question: models.CareerQuestionnaireSession
) -> dict[str, Any]:
    db = repo.session
    chart = await _owned(db, g)
    await db.refresh(question, with_for_update=True)
    if (question.career_profile_id, question.chart_id, question.status, question.questionnaire_version) != (
        g.career_profile_id,
        g.chart_id,
        "completed",
        QUESTIONNAIRE_VERSION,
    ):
        raise ValueError("career_questionnaire_changed")
    rows = await repo.list_questionnaire_answers(question.id)
    if any(row.chart_id != g.chart_id for row in rows):
        raise ValueError("career_mixed_answers")
    form = CareerQuestionnaireCompleted.model_validate({r.question_key: r.answer.get("value") for r in rows})
    if questionnaire_answers_hash(form) != question.answers_hash:
        raise ValueError("career_answers_changed")
    facts = (await db.scalars(select(NatalFact).filter_by(chart_id=chart.id))).all()
    houses = (await db.scalars(select(NatalHouse).filter_by(chart_id=chart.id))).all()
    packet = build_career_expert_messages(chart=chart, facts=facts, houses=houses, answers=form)
    return Journal(
        contract="career_expert_job_v1",
        target=_target(g),
        versions=_versions(),
        provider=settings.LLM_PROVIDER,
        model=settings.LLM_MODEL,
        calls=settings.CAREER_EXPERT_CALLS,
        packet=packet,
    ).model_dump()


class Receipt(BaseModel):
    raw: str | None = Field(default=None, repr=False)


def _decode(response: object) -> Receipt:
    if not isinstance(response, dict) or response.get("error") is not None:
        return Receipt()
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        return Receipt()
    msg = choices[0].get("message")
    if (
        choices[0].get("finish_reason") != "stop"
        or not isinstance(msg, dict)
        or msg.get("refusal")
        or not isinstance(msg.get("content"), str)
    ):
        return Receipt()
    return Receipt(raw=msg["content"])


async def _save(db: AsyncSession, g: models.CareerGeneration, j: Journal, stage: str) -> None:
    if not isinstance(db.bind, AsyncConnection) or db.bind.invalidated:
        raise RuntimeError("career_fence_lost")
    g.pending_publication = j.model_dump()
    g.status = "generating_sections"
    g.diagnostics = {"stage": stage, "expert": True}
    await db.execute(text("SET LOCAL synchronous_commit = on"))
    await db.commit()


async def _advance(db: AsyncSession, g: models.CareerGeneration, j: Journal) -> None:
    if j.intent is not None:
        j.error = "outcome_unknown"
        return
    while True:
        step = None
        if j.original is not None:
            proofs = tuple(ProofAnswer(**answer) for answer in j.answers)
            step = prepare(Manuscript(body=j.original), proofs, calls=j.calls)
            if step.document is not None:
                return
        if not (
            settings.CAREER_EXPERT_ENABLED
            and g.user_id in settings.CAREER_EXPERT_USER_IDS
            and settings.CAREER_REPORT_ENABLED
            and settings.LLM_ENABLED
            and settings.LLM_PROVIDER == j.provider == "deepseek"
            and j.model == settings.LLM_MODEL
        ):
            j.error = "expert_unavailable"
            return
        provider = get_llm_provider(settings.model_copy(update={"LLM_MAX_RETRIES": 0}))
        if not isinstance(provider, DeepSeekProvider) or provider.max_retries != 0:
            raise ValueError("unsafe_provider")
        await _owned(db, g)
        stage = "author" if step is None else step.stage
        if not stage:
            raise ValueError("missing_stage")
        j.intent = stage
        await _save(db, g, j, stage)
        if step is None:
            result = await send_frozen_author(provider, j.packet)
            if isinstance(result, Incomplete):
                j.error = "outcome_unknown" if result.status == "unknown" else "incomplete_author"
                return
            j.original = result.body
            j.packet = []
        else:
            proof = await provider.send_messages(messages=list(step.messages), schema=Receipt, decode=_decode)
            if proof.raw is None:
                j.error = "outcome_unknown"
                return
            j.answers.append(dict(raw=proof.raw, digest=step.digest, finish="stop"))
        j.intent = None
        await _save(db, g, j, "saved")


def checkpoint(g: models.CareerGeneration) -> Journal:
    j = Journal.model_validate(g.pending_publication)
    if g.report_id or j.target != _target(g) or j.versions != _versions() or g.operation != "create":
        raise ValueError("invalid_expert_job")
    if j.original is None and (j.answers or not j.packet):
        raise ValueError("missing_expert_source")
    if j.original is not None and not j.original.strip():
        raise ValueError("empty_author")
    return j


def reject_checkpoint(g: models.CareerGeneration) -> None:
    # An unreadable checkpoint never grants permission to resend.
    unknown = (g.pending_publication or {}).get("intent")
    g.diagnostics = {"error": "outcome_unknown" if unknown else "invalid_checkpoint", "stage": "failed", "expert": True}
    g.status = "failed"
    g.pending_publication = None


async def advance(db: AsyncSession, g: models.CareerGeneration) -> None:
    j = checkpoint(g)
    if j.error:
        return
    try:
        await _advance(db, g, j)
    except (ValueError, LLMError, TimeoutError):
        j.error = "outcome_unknown" if j.intent else "expert_unavailable"
    if j.error:
        await _save(db, g, j, "stopped")


async def publish(db: AsyncSession, g: models.CareerGeneration) -> models.CareerReport | None:
    j = checkpoint(g)
    if g.status != "generating_sections":
        raise ValueError("invalid_publication")
    if j.error or j.intent:
        g.diagnostics = {"error": j.error or "outcome_unknown", "stage": "failed", "expert": True}
        g.status = "failed"
        g.pending_publication = None
        return None
    if not j.original:
        raise ValueError("missing_author")
    final = prepare(Manuscript(body=j.original), tuple(ProofAnswer(**a) for a in j.answers), calls=j.calls)
    doc = final.document
    if not doc:
        raise ValueError("unfinished_proof")
    version = await CareerRepository(db).allocate_report_version(g.career_profile_id)
    await _owned(db, g)
    report = models.CareerReport(
        id=uuid4(),
        career_profile_id=g.career_profile_id,
        chart_id=g.chart_id,
        generation_id=g.generation_id,
        idempotency_key=g.idempotency_key,
        version=version,
        status="ready",
        scoring_version=INPUT_VERSION,
        reference_version=VERSION,
        questionnaire_version=QUESTIONNAIRE_VERSION,
        prompt_version=PROMPT_VERSION,
        deterministic_payload={},
        narrative_payload={
            "original": j.original,
            "answers": j.answers,
            "model": j.model,
            "digest": final.digest,
            "versions": j.versions,
            "calls": j.calls,
        },
        assembled_payload=dict(
            contract_version="career_expert_document_v1", blocks=doc.wire(), outline=doc.outline.model_dump(mode="json")
        ),
    )
    db.add(report)
    await db.flush()
    g.report_id = report.id
    g.status = "ready"
    g.diagnostics = {"stage": "ready", "expert": True}
    g.pending_publication = None
    return report


def terminal(g: models.CareerGeneration) -> bool:
    j = checkpoint(g)
    if j.intent or j.error:
        return True
    if not j.original:
        return False
    return (
        prepare(Manuscript(body=j.original), tuple(ProofAnswer(**a) for a in j.answers), calls=j.calls).document
        is not None
    )
