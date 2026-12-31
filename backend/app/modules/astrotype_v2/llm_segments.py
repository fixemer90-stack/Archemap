"""Self V3 structured requests, synthesis and chapter decoding."""

from __future__ import annotations

import json
import re
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Literal, cast

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator

from app.modules.astrotype_v2 import self_expert as expert
from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.outline import SelfIdea, SelfOutline, plan_self
from app.modules.astrotype_v2.segment_inputs import SelfPacket, self_chapter
from app.modules.astrotype_v2.segment_validation import (
    SelfRefusalError,
    check_self_prose,
    eligible_draft,
    placement_hint,
)
from app.modules.astrotype_v2.self_prompts_v3 import (
    ARIES_WORDING,
    CHAPTER_V3,
    CHAPTER_V3_EXPLICIT,
    CHAPTER_V3_FREE,
    PORTRAIT_PROMPTS,
    PORTRAIT_V1,
    PORTRAIT_V2,
    REPAIR_ADVICE,
    REPAIR_V3,
    SYNTHESIS_V3,
    depth_prompt,
    portrait_format,
    portrait_prompt,
    revised_author,
)
from app.modules.llm.providers.deepseek import DeepSeekProvider


class _SelfResponse(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, str_strip_whitespace=True)


class SelfHypothesis(_SelfResponse):
    role: str = Field(min_length=1)
    idea: str = Field(min_length=1)
    supports: list[str] = Field(min_length=1)
    counterpoints: list[str]
    limits: str = Field(min_length=1)

    @field_validator("idea", "limits")
    @classmethod
    def validate_prose(cls, value: str) -> str:
        # References from any packet belong only in the two structured arrays.
        if re.search(r"[0-9a-fA-F]{16}_[0-9]+", value):
            raise ValueError("inline_reference")
        if "\x00" in value:
            raise ValueError("invalid_jsonb_text")
        return value


class SelfSynthesis(_SelfResponse):
    version: Literal["self_synthesis_v3"]
    hypotheses: list[SelfHypothesis] = Field(min_length=1)
    conflicts: list[SelfHypothesis]


@dataclass(frozen=True, slots=True)
class AcceptedSelf:
    packet: SelfPacket
    synthesis_json: str
    plan: SelfOutline
    revised: bool = False
    five: bool = False
    person: bool = False
    named: bool = False


def accept_self(packet: SelfPacket, raw: object, *, prompt: str = "self_chapter_v3_output") -> AcceptedSelf:
    if prompt in five.PROMPTS:
        return five.accept(packet, raw, person=prompt in five.PERSON_PROMPTS, named=prompt == five.NAMED)
    if prompt in PORTRAIT_PROMPTS:
        from app.modules.astrotype_v2.self_portrait import accept_portrait

        return accept_portrait(packet, raw, revised=prompt == "self_chapter_v3_portrait2")
    result = SelfSynthesis.model_validate(raw)
    plan = _checked_plan(packet, result.hypotheses, result.conflicts)
    return AcceptedSelf(packet, result.model_dump_json(), plan)


def _checked_plan(packet: SelfPacket, hypotheses: list[SelfHypothesis], conflicts: list[SelfHypothesis]) -> SelfOutline:
    refs = packet.refs
    claims: dict[str, object] = {}
    for key, encoded in packet.rows:
        fact = json.loads(encoded)
        if "aspect" in fact:
            claims[key] = fact["aspect"]
            if fact["orb"] is not None:
                claims[key.removesuffix("aspect") + "orb_degrees"] = fact["orb"]
        else:
            claims[key] = fact.get("value", fact.get("share"))
    ideas = []
    for item in conflicts:
        if item.role != "tension" or not item.counterpoints:
            raise ValueError("invalid_self_conflict")
    for row in hypotheses + conflicts:
        used = row.supports + row.counterpoints
        if len(used) != len(set(used)) or not set(used) <= refs.keys():
            raise ValueError("invalid_self_reference")
        if packet.scope in row.idea or packet.scope in row.limits:
            raise ValueError("inline_reference")
        supports = tuple(refs[x] for x in row.supports if not refs[x].endswith(".share"))
        counters = tuple(refs[x] for x in row.counterpoints if not refs[x].endswith(".share"))
        if not supports:
            raise ValueError("missing_primary_support")
        ideas.append(SelfIdea(row.idea, row.role, supports, counters))
    plan = plan_self(claims, tuple(ideas))
    if not plan.complete or any(ch.excluded for ch in plan.chapters):
        raise ValueError("incomplete_self_outline")
    return plan


class SelfChapter(_SelfResponse):
    model_config = ConfigDict(str_strip_whitespace=False)
    _notes: tuple[str, ...] = PrivateAttr(default=())

    @property
    def review_notes(self) -> tuple[str, ...]:
        return self._notes

    version: Literal["self_chapter_v3"]
    key: str
    body: str = Field(min_length=1)


SelfResult = AcceptedSelf | SelfChapter | five.Research | expert.Result


@dataclass(frozen=True, slots=True)
class ChapterRepair:
    code: str
    local_ref: str | None = None
    draft: str | None = field(default=None, repr=False)


@dataclass(frozen=True, slots=True)
class SelfRequest:
    source: SelfPacket | AcceptedSelf
    key: str | None
    chapter_prompt: Literal[
        "self_chapter_v3_initial",
        "self_chapter_v3_free",
        "self_chapter_v3_explicit",
        "self_chapter_v3_depth",
        "self_chapter_v3_wording",
        "self_chapter_v3_output",
        "self_chapter_v3_portrait",
        "self_chapter_v3_portrait2",
        "self_chapter_v3_five",
        "self_chapter_v3_person",
        "self_chapter_v3_named",
        "self_expert_v1",
        "self_expert_ru_v1",
        "self_expert_repair_v1",
    ] = "self_chapter_v3_output"

    repair: ChapterRepair | None = None
    research: str | None = None
    original_digest: str | None = None
    proof_answers: tuple[str, ...] = ()

    @property
    def input_bytes(self) -> int:
        return _input_bytes(self.messages())

    def messages(self) -> list[dict[str, str]]:
        if self.chapter_prompt in expert.PROMPTS:
            if (
                not isinstance(self.source, SelfPacket)
                or self.key
                not in (("expert", *expert.PROOF_KEYS) if self.chapter_prompt == expert.REPAIR else expert.STAGES)
                or (self.key != "expert") != (self.research is not None)
            ):
                raise ValueError("invalid_expert_request")
            return expert.messages(self.source, self.research, prompt=self.chapter_prompt, answers=self.proof_answers)
        if self.chapter_prompt in five.PROMPTS:
            person = self.chapter_prompt in five.PERSON_PROMPTS
            named = self.chapter_prompt == five.NAMED
            if isinstance(self.source, SelfPacket):
                data = five.context(self.source)
                if self.key == "research" and self.research is None:
                    return five.messages("synthesis", data)
                if person and self.key == "person" and self.research:
                    data["research"] = self.research
                    return five.messages("person", data, person=True)
                if self.key is None and self.research:
                    data["portrait"] = self.research
                    return five.messages("plan", data, person=person, named=named)
            elif self.source.person == person and self.source.named == named and self.key in five.PARTS and self.key:
                return five.messages(self.key, five.study_context(self.source), person=person, named=named)
            raise ValueError("invalid_five_stage")
        revised = self.chapter_prompt == "self_chapter_v3_portrait2"
        if isinstance(self.source, SelfPacket) and self.key is None:
            prompt, payload = SYNTHESIS_V3, self.source.payload()
            if self.chapter_prompt in PORTRAIT_PROMPTS:
                from app.modules.astrotype_v2.outline import SELF_V3

                prompt = portrait_format(PORTRAIT_V2, payload["facts"]) if revised else PORTRAIT_V1
                payload.pop("version")
                payload["topics"] = [{"key": t.key, "title": t.title} for t in SELF_V3]
        elif isinstance(self.source, AcceptedSelf) and self.key is not None:
            if self.source.revised != revised:
                raise ValueError("self_synthesis_mismatch")
            portrait = self.chapter_prompt in PORTRAIT_PROMPTS
            if portrait:
                from app.modules.astrotype_v2.self_portrait import author_context

                payload = author_context(self.source, self.key)
            else:
                payload = self_chapter(self.source, self.key)
            facts = cast(list[dict[str, object]], payload["facts"])
            if revised:
                prompt = portrait_format(revised_author(self.key), facts)
            elif portrait or self.chapter_prompt in (
                "self_chapter_v3_depth",
                "self_chapter_v3_wording",
                "self_chapter_v3_output",
            ):
                output_only = self.chapter_prompt == "self_chapter_v3_output"
                if output_only:
                    # Keep the input schema tag internal; the author only emits the chapter schema.
                    payload = {field: value for field, value in payload.items() if field != "version"}
                prompt = portrait_prompt(self.key) if portrait else depth_prompt(self.key, output_only=output_only)
                if self.chapter_prompt != "self_chapter_v3_depth" and any(
                    f.get("property") == "sign" and f.get("value") == "Aries" for f in facts
                ):
                    prompt += "\n" + ARIES_WORDING
            else:
                prompt = {
                    "self_chapter_v3_initial": CHAPTER_V3,
                    "self_chapter_v3_free": CHAPTER_V3_FREE,
                    "self_chapter_v3_explicit": CHAPTER_V3_EXPLICIT,
                }[self.chapter_prompt]
            if self.repair:
                local = next((f for f in facts if f["ref"] == self.repair.local_ref), None)
                hint = placement_hint(local) or f"Проверь аспект по {local['ref']}. " if local else ""
                prompt += "\n" + REPAIR_V3 + "\n" + hint + REPAIR_ADVICE[self.repair.code]
                if self.repair.draft:
                    payload["draft"] = self.repair.draft
        else:
            raise ValueError("invalid_self_stage")
        return [
            {"role": "system", "content": prompt},
            {
                "role": "user",
                "content": json.dumps(
                    payload, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")
                ),
            },
        ]


def self_request(source: SelfPacket | AcceptedSelf, key: str | None = None) -> SelfRequest:
    return SelfRequest(source, key)


@dataclass(frozen=True, slots=True)
class CapacityFailure:
    actual_bytes: int
    limit_bytes: int
    reason: str = "self_context_exceeded"
    decision: str = "rebuild_input"


def _input_bytes(messages: list[dict[str, str]]) -> int:
    return len(json.dumps(messages, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


async def send_self(
    provider: DeepSeekProvider,
    request: SelfRequest,
    *,
    limit_bytes: int,
    record: Callable[[CapacityFailure], None],
    rejected: Callable[[ChapterRepair], None] | None = None,
) -> SelfResult:
    """The caller sets the input budget after reserving output and provider overhead."""
    messages = request.messages()
    size = _input_bytes(messages)
    if type(limit_bytes) is not int or size > limit_bytes:
        failure = CapacityFailure(size, limit_bytes)
        record(failure)
        raise ValueError(failure.reason)
    if request.chapter_prompt in expert.PROMPTS:
        packet = request.source
        if not isinstance(packet, SelfPacket):
            raise ValueError("invalid_expert_request")
        return await provider.send_messages(
            messages=messages,
            schema=expert.Result,
            markdown=request.key == "expert",
            decode=lambda r: expert.decode(
                r,
                packet,
                request.research,
                request.original_digest,
                prompt=request.chapter_prompt,
                answers=request.proof_answers,
            ),
        )
    if request.chapter_prompt in five.PROMPTS:
        if isinstance(request.source, SelfPacket):
            if request.key in ("research", "person"):
                research = await provider.send_messages(
                    messages=messages, schema=five.Research, decode=lambda r: five.decode(r, five.Research)
                )
                five.private(research.portrait, request.source)
                return research
            plan = await provider.send_messages(
                messages=messages, schema=five.Plan, decode=lambda r: five.decode(r, five.Plan)
            )
            return five.accept(
                request.source,
                {"portrait": request.research, **plan.model_dump()},
                person=request.chapter_prompt in five.PERSON_PROMPTS,
                named=request.chapter_prompt == five.NAMED,
            )
        part = request.key or ""
        pair_schema = five.pair_schema(request.chapter_prompt)
        pair = await provider.send_messages(
            messages=messages, schema=pair_schema, decode=lambda r: five.decode(r, pair_schema)
        )
        pair.checked(part, request.source.packet)
        return SelfChapter(version="self_chapter_v3", key=part, body=pair.model_dump_json())
    if isinstance(request.source, SelfPacket):
        if request.chapter_prompt in PORTRAIT_PROMPTS:
            from app.modules.astrotype_v2.self_portrait import Portrait

            reading = await provider.send_messages(messages=messages, schema=Portrait)
            return accept_self(request.source, reading.model_dump(), prompt=request.chapter_prompt)
        response = await provider.send_messages(messages=messages, schema=SelfSynthesis)
        return accept_self(request.source, response.model_dump())
    chapter = await provider.send_messages(
        messages=messages,
        schema=SelfChapter,
        decode=lambda response: decode_self_chapter(
            response, request.key, paragraphs=request.chapter_prompt == "self_chapter_v3_portrait2"
        ),
    )
    try:
        chapter._notes = check_self_prose(chapter.body, request.source.packet.rows)
    except SelfRefusalError as exc:
        if rejected and exc.fact_key:
            # Resolve only against the author's projection. Never send the full snapshot key.
            fact = json.loads(dict(request.source.packet.rows)[exc.fact_key])
            local = json.loads(messages[1]["content"])["facts"]
            for row in local:
                if row == {**fact, "ref": row["ref"]}:
                    draft = chapter.body if eligible_draft(chapter.body, exc.fact_key) else None
                    rejected(ChapterRepair(exc.code, row["ref"], draft))
                    break
            else:
                rejected(ChapterRepair(exc.code))
        elif rejected and exc.code in REPAIR_ADVICE:
            rejected(ChapterRepair(exc.code))
        raise
    return chapter


def _chapter_json(content: str, paragraphs: bool) -> object:
    try:
        return json.loads(content)
    except json.JSONDecodeError as error:
        if not paragraphs or content[error.pos : error.pos + 1] not in ("\r", "\n"):
            raise
    # Locate the end of the body only. Never accept a permissively decoded object.
    match = re.search(r'"body"\s*:\s*"', content)
    if not match:
        raise ValueError("invalid_json")
    start = match.end() - 1
    body, end = json.JSONDecoder(strict=False).raw_decode(content, start)
    encoded = content[start:end].replace("\r", r"\r").replace("\n", r"\n")
    data = json.loads(content[:start] + encoded + content[end:])
    if not isinstance(data, dict) or data.get("body") != body:
        raise ValueError("invalid_json")
    return data


def decode_self_chapter(response: object, expected: str | None, *, paragraphs: bool = False) -> SelfChapter:
    if not isinstance(response, dict):
        raise SelfRefusalError("transport", "invalid_response")
    choices = response.get("choices")
    choice = choices[0] if isinstance(choices, list) and choices else None
    if not isinstance(choice, dict) or choice.get("finish_reason") != "stop":
        raise SelfRefusalError("transport", "incomplete")
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if not isinstance(content, str):
        raise SelfRefusalError("transport", "missing_content")
    try:
        data = _chapter_json(content, paragraphs)
    except (ValueError, RecursionError):
        data = ...
    if data is ...:
        raise SelfRefusalError("json", "invalid_json")
    if not isinstance(data, dict):
        raise SelfRefusalError("contract", "invalid_object")
    if data.get("version") != "self_chapter_v3":
        raise SelfRefusalError("contract", "wrong_version")
    if expected is None or data.get("key") != expected:
        raise SelfRefusalError("contract", "wrong_key")
    body = data.get("body")
    if not isinstance(body, str):
        raise SelfRefusalError("contract", "body_type")
    if not body.strip():
        raise SelfRefusalError("contract", "empty_body")
    if "\x00" in body or re.search(r"[\ud800-\udfff]", body):
        raise SelfRefusalError("contract", "invalid_text")
    return SelfChapter(version="self_chapter_v3", key=expected, body=body)
