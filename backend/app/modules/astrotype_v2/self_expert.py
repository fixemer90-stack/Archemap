# ruff: noqa: RUF001, E501
"""Expert Markdown and a language-only decision, independent of publication."""

import json
from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict

from app.modules.astrotype_v2 import self_repair as repair
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from app.modules.astrotype_v2.segment_validation import check_self_prose
from app.modules.astrotype_v2.self_calculation_labels import expert_labels
from app.modules.astrotype_v2.self_markdown import Draft, parse_local, with_title_hint
from app.modules.astrotype_v2.self_proofreading import language_messages, review_local

PROMPT = "self_expert_v1"
RUSSIAN = "self_expert_ru_v1"
REPAIR = "self_expert_repair_v1"
PROMPTS = (PROMPT, RUSSIAN, REPAIR)
STAGES = ("expert", "proof")
PROOF_KEYS = repair.KEYS
INSTRUCTION = """Ты профессиональный астролог с глубоким пониманием психологии личности. Проведи подробный комплексный анализ представленной натальной карты. Рассмотри её как единую систему, самостоятельно определи наиболее значимые особенности и взаимосвязи.

Основное внимание удели самому человеку. Расскажи о его характере, мышлении, мотивации, эмоциональной сфере, поведении, способностях, отношениях и внутренних противоречиях.

Пиши для человека, который хочет разобраться в себе, а не изучать астрологию. Используй астрологические знания как основу анализа, а профессиональную терминологию — там, где она действительно помогает понять вывод. Отдавай предпочтение содержательным психологическим наблюдениям и объяснению причинно-следственных связей.

Сохраняй глубину, подробность и индивидуальность анализа. Пиши естественным человеческим языком.

Пиши по-русски в Markdown. Для индивидуального названия используй #, для глав ##, для подразделов ###. Композицию выбери самостоятельно. Учитывай ограничения точности расчётов, отличай интерпретации от фактов биографии."""


class Result(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    body: str
    digest: str
    rejected: bool = False
    hint: int | None = None
    packet: str | None = None
    pending: bool = False


def checked(source: str, packet: SelfPacket) -> Draft:
    from app.modules.astrotype_v2.self_five import private

    private(source, packet)
    doc = parse_local(source)
    if not doc.blocks:
        raise ValueError("empty_expert")
    signs: set[tuple[str, str]] = set()
    for block in doc.blocks:
        check_self_prose(block.text, packet.rows, asserted_signs=signs)
    return doc


def messages(
    packet: SelfPacket, source: str | None, *, prompt: str = PROMPT, answers: tuple[str, ...] = ()
) -> list[dict[str, str]]:
    if source is not None:
        doc = checked(source, packet)
        if prompt == REPAIR and answers:
            return repair.messages(doc, repair.replay(doc, answers, lambda body: checked(body, packet)))
        return list(language_messages(source, russian=prompt != PROMPT))
    data = packet.payload()
    data.pop("version")
    data["facts"] = [json.loads(raw) for _, raw in packet.rows]
    instruction = INSTRUCTION
    if prompt != PROMPT:
        instruction += "\nНазвания планет, знаков зодиака, аспектов и другие профессиональные термины пиши по-русски, в естественном падеже, в том числе в заголовках."
    return [
        {"role": "system", "content": instruction},
        {"role": "user", "content": json.dumps(expert_labels(data) if prompt != PROMPT else data, ensure_ascii=False)},
    ]


def decode(
    response: object,
    packet: SelfPacket,
    source: str | None = None,
    expected: str | None = None,
    *,
    prompt: str = PROMPT,
    answers: tuple[str, ...] = (),
) -> Result:
    choices = response.get("choices") if isinstance(response, dict) else None
    if (
        not isinstance(choices, list)
        or len(choices) != 1
        or not isinstance(choices[0], dict)
        or choices[0].get("finish_reason") != "stop"
    ):
        raise ValueError("incomplete_expert_stage")
    message = choices[0].get("message")
    raw = message.get("content") if isinstance(message, dict) else None
    if not isinstance(raw, str):
        raise ValueError("missing_content")
    if source is None:
        return Result(body=raw, digest=checked(raw, packet).digest)
    doc = checked(source, packet)
    if doc.digest != expected:
        raise ValueError("stale_source")
    if prompt == REPAIR:
        return decision(doc, packet, answers, raw)
    try:
        candidate = review_local(source, raw, expected=doc.digest, finish="stop", russian=prompt == RUSSIAN)
        body = candidate.corrected.source_markdown
        checked(body, packet)
    except ValueError:
        return Result(body=source, digest=doc.digest, rejected=True)
    return Result(
        body=body,
        digest=doc.digest,
        hint=candidate.corrected.outline.title_id,
        packet=candidate.packet.model_dump_json(),
    )


def decision(doc: Draft, packet: SelfPacket, answers: tuple[str, ...], raw: str) -> Result:
    state = repair.replay(doc, (*answers, raw), lambda body: checked(body, packet))
    return Result(
        body=state.body,
        digest=doc.digest,
        rejected=bool(state.issues),
        hint=state.hint,
        packet=json.dumps(raw),
        pending=state.pending,
    )


def origin(snapshot: UUID, policy: dict[str, Any], digest: str) -> dict[str, Any]:
    if policy.get("prompt") not in PROMPTS or (policy.get("editor"), policy.get("parser"), policy.get("fallback")) != (
        "proof_v2",
        "self_md_v2",
        "checked_original",
    ):
        raise ValueError("unsupported_expert_policy")
    return dict(
        snapshot=str(snapshot), model=policy["model"], prompt=policy["prompt"], parser="self_md_v2", digest=digest
    )


def validate(
    snapshot: UUID,
    policy: dict[str, Any],
    packet: SelfPacket,
    source: str | None,
    result: Result,
    answers: tuple[str, ...] = (),
) -> dict[str, Any]:
    doc = checked(result.body if source is None else source, packet)
    if result.digest != doc.digest or packet.snapshot_id != snapshot:
        raise ValueError("stale_source")
    meta = origin(snapshot, policy, doc.digest)
    if source is not None and policy["prompt"] == REPAIR:
        raw = json.loads(result.packet or "null")
        if not isinstance(raw, str) or result != decision(doc, packet, answers, raw):
            raise ValueError("invalid_proof_origin")
        return dict(
            meta,
            editor="proof_v2",
            rejected=result.rejected,
            hint=result.hint,
            packet=result.packet,
            pending=result.pending,
        )
    if source is None or result.rejected:
        if result != Result(body=doc.source_markdown, digest=doc.digest, rejected=source is not None):
            raise ValueError("invalid_original")
    else:
        candidate = review_local(
            source, result.packet or "", expected=doc.digest, finish="stop", russian=policy["prompt"] == RUSSIAN
        )
        if candidate.corrected.source_markdown != result.body or candidate.corrected.outline.title_id != result.hint:
            raise ValueError("invalid_candidate")
        checked(result.body, packet)
    if source is not None:
        meta.update(editor="proof_v2", rejected=result.rejected, hint=result.hint, packet=result.packet)
    return meta


def chain(
    snapshot: UUID,
    policy: dict[str, Any],
    packet: SelfPacket,
    source: str,
    rows: dict[str, tuple[str, dict[str, Any]]],
    *,
    final: bool,
) -> tuple[str, ...]:
    answers: tuple[str, ...] = ()
    pending = True
    for key in repair.KEYS[: len(rows)]:
        if not pending or key not in rows:
            raise ValueError("invalid_proof_chain")
        body, meta = rows[key]
        result = Result(
            body=body,
            digest=meta["digest"],
            rejected=meta["rejected"],
            hint=meta["hint"],
            packet=meta["packet"],
            pending=meta["pending"],
        )
        if validate(snapshot, policy, packet, source, result, answers) != meta:
            raise ValueError("invalid_proof_chain")
        answers += (json.loads(result.packet or "null"),)
        pending = result.pending
    exhausted = len(answers) + 1 == policy["calls"]
    if final != (not pending or exhausted) or len(answers) != len(rows) or len(answers) + 1 > policy["calls"]:
        raise ValueError("incomplete_proof_chain")
    return answers


def assemble(
    snapshot: UUID, policy: dict[str, Any], packet: SelfPacket, rows: dict[str, tuple[str, dict[str, Any]]]
) -> dict[str, Any]:
    if "expert" not in rows or (policy["prompt"] != REPAIR and set(rows) != set(STAGES)):
        raise ValueError("incomplete_expert")
    source, base = rows["expert"]
    body, meta = rows["proof"]
    draft = checked(source, packet)
    if base != origin(snapshot, policy, draft.digest):
        raise ValueError("invalid_expert_origin")
    if policy["prompt"] == REPAIR:
        answers = chain(snapshot, policy, packet, source, {k: v for k, v in rows.items() if k != "expert"}, final=True)
        body, meta = rows[repair.KEYS[len(answers) - 1]]
        doc = with_title_hint(checked(body, packet), meta["hint"])
        return dict(title=doc.title, blocks=doc.wire(), outline=doc.outline.model_dump(mode="json"))
    result = Result(
        body=body, digest=draft.digest, rejected=meta.get("rejected"), hint=meta.get("hint"), packet=meta.get("packet")
    )
    if validate(snapshot, policy, packet, source, result) != meta:
        raise ValueError("invalid_proof_origin")
    doc = with_title_hint(checked(body, packet), result.hint)
    return dict(title=doc.title, blocks=doc.wire(), outline=doc.outline.model_dump(mode="json"))
