# ruff: noqa: E501
"""Prompt construction and segment-level LLM runner for Astrotype v2."""

from __future__ import annotations

import hashlib
import json
import re
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, Protocol, cast

from pydantic import BaseModel, ConfigDict, Field, PrivateAttr, field_validator

from app.infrastructure.celery_async import check_worker_soft_timeout
from app.modules.astrotype_v2 import models
from app.modules.astrotype_v2.outline import SelfIdea, SelfOutline, plan_self
from app.modules.astrotype_v2.schemas import ReportSegmentOutputV2, SectionRenderInputV2
from app.modules.astrotype_v2.segment_inputs import SelfPacket, self_chapter
from app.modules.astrotype_v2.segment_validation import (
    SegmentValidationError,
    SelfRefusalError,
    check_self_prose,
    eligible_draft,
    placement_hint,
    validate_segment_output_v2,
)
from app.modules.astrotype_v2.self_prompts_v3 import (
    ARIES_WORDING,
    CHAPTER_V3,
    CHAPTER_V3_EXPLICIT,
    CHAPTER_V3_FREE,
    REPAIR_ADVICE,
    REPAIR_V3,
    SYNTHESIS_V3,
    depth_prompt,
)
from app.modules.llm.providers.deepseek import DeepSeekProvider

DEFAULT_SEGMENT_PROMPT_VERSION = "astrotype_v2_segment_v2_depth"


class SegmentLLMProvider(Protocol):
    """Minimal provider boundary for one v2 report segment."""

    provider_name: str
    model_name: str

    async def generate_segment(self, *, prompt: str, section_input: SectionRenderInputV2) -> dict[str, Any]:
        """Return raw JSON-like data for one section."""
        ...


class StructuredLLMProvider(Protocol):
    """Generic project LLM provider boundary used by existing provider factory."""

    async def generate_structured(
        self,
        *,
        prompt: str,
        narrative_input: Any,
        schema: type[ReportSegmentOutputV2],
    ) -> ReportSegmentOutputV2:
        """Generate and validate a structured model response."""
        ...


class StructuredSegmentProviderAdapter:
    """Adapt the generic provider factory to the v2 segment provider boundary."""

    def __init__(self, *, provider: StructuredLLMProvider, provider_name: str, model_name: str) -> None:
        self._provider = provider
        self.provider_name = provider_name
        self.model_name = model_name

    async def generate_segment(self, *, prompt: str, section_input: SectionRenderInputV2) -> dict[str, Any]:
        response = await self._provider.generate_structured(
            prompt=prompt,
            narrative_input=cast(Any, section_input),
            schema=ReportSegmentOutputV2,
        )
        return response.model_dump(mode="json")


def build_segment_prompt(section_input: SectionRenderInputV2) -> str:
    """Build the system prompt for one upper narrative section."""

    payload_json = json.dumps(section_input.to_payload(), ensure_ascii=False, sort_keys=True)
    length_contract = _section_length_contract(section_input.section_id)
    return f"""
You are writing an Astrotype v2 natal-only personality report segment.

Write only this section: {section_input.section_id} — {section_input.section_title}.
Write a deep psychological reading of this one section, not a broad life overview.
Use only the provided JSON facts, themes, boundaries, and evidence ids.
Return typed JSON matching contract_version report_segment_output_v2.
Do not include reasoning, analysis, markdown, or prose outside the JSON object.

Depth contract:
- Product depth target: {length_contract}. This is separate from the technical emptiness floor used only to detect malformed empty output.
- Count words conservatively. If the body is below this product depth target, it is invalid JSON for this task.
- Do not set continuation_complete=true unless the body already satisfies the target word and paragraph floor.
- Do not shrink, summarize, or compress the section to satisfy provider limits. If provider output is cut, set continuation_complete=false and continuation_cursor.
- Cover every owned theme and every owned evidence id with developed explanation.
- Build the section through this chain: central formula → psychological mechanism → lived manifestation → inner tension or polarity → protective/shadow strategy → mature integrated expression → soft self-check or integration cue.
- Explain inner mechanisms and lived patterns; do not produce generic horoscope filler.
- Do not use placements, aspects, houses, or evidence ids as the section structure; transform technical facts into interpretation.
- Reference themes may be used only for continuity.
- Never expand forbidden_theme_ids.
- Do not render the deterministic lower calculation layer, tables, infographic data or factual-basis appendix.
- Do not invent chart facts, unsupported aspects, houses, planets or evidence ids.
- Do not mention socionics, archetype labels, Model A, function strengths or typology systems.

Output JSON object shape exactly:
{{
  "contract_version": "report_segment_output_v2",
  "section_id": "{section_input.section_id}",
  "title": "{section_input.section_title}",
  "body": "long Russian prose with blank-line-separated paragraphs",
  "covered_theme_ids": ["owned theme ids from Provided JSON"],
  "evidence_ids": ["owned evidence ids from Provided JSON"],
  "continuation_complete": true,
  "continuation_cursor": null,
  "notes": []
}}
Do not echo or return section_render_input_v2. The response must contain body.

Provided JSON:
{payload_json}
""".strip()


def _section_length_contract(section_id: str) -> str:
    if section_id == "core_pattern":
        return "450-700 words and 4-6 developed paragraphs unless continuation is needed"
    return "300-500 words and 3-5 developed paragraphs unless continuation is needed"


async def run_segment_generation_v2(
    *,
    provider: SegmentLLMProvider,
    section_input: SectionRenderInputV2,
    outline_id: uuid.UUID,
    prompt_version: str = DEFAULT_SEGMENT_PROMPT_VERSION,
) -> models.ReportSegmentGeneration:
    """Run one section request and return a persistable segment generation row."""

    prompt = build_segment_prompt(section_input)
    validation_error: SegmentValidationError | None = None
    for attempt in range(2):
        retry_prompt = prompt
        if validation_error is not None:
            retry_prompt = (
                f"{prompt}\n\n"
                "Your previous JSON failed validation. Return the same section again as valid JSON only. "
                f"Validation error: {validation_error}. "
                "Do not change section_id. Use only allowed evidence_ids and covered_theme_ids. "
                "If the body was underdeveloped, preserve the same product depth contract: "
                f"{_section_length_contract(section_input.section_id)}. "
                "Do not return a short overview. Do not set continuation_complete=true below the floor. "
                "Include mechanism, lived manifestation, tension, protection or shadow, mature expression, and a soft self-check cue."
            )
        check_worker_soft_timeout()
        raw_response = await provider.generate_segment(prompt=retry_prompt, section_input=section_input)
        parsed = ReportSegmentOutputV2.model_validate(raw_response)
        try:
            validated = validate_segment_output_v2(output=parsed, section_input=section_input)
            break
        except SegmentValidationError as exc:
            validation_error = exc
            if attempt >= 1:
                raise
    else:  # pragma: no cover - loop always exits or raises
        raise SegmentValidationError("segment validation retry exhausted")
    status = "ready" if validated.continuation_complete else "continuation_required"

    request_payload = section_input.to_payload()
    response_payload = validated.model_dump(mode="json")
    return models.ReportSegmentGeneration(
        chart_id=section_input.chart_id,
        outline_id=outline_id,
        section_key=section_input.section_id,
        status=status,
        provider=provider.provider_name,
        model=provider.model_name,
        prompt_version=prompt_version,
        payload={
            "request": request_payload,
            "request_hash": _stable_hash(request_payload),
            "prompt_hash": _stable_hash({"prompt": prompt}),
            "response": response_payload,
            "response_hash": _stable_hash(response_payload),
            "retry_scope": "section_only",
            "continuation": _continuation_payload(validated),
        },
        error=None,
    )


def _continuation_payload(output: ReportSegmentOutputV2) -> dict[str, Any]:
    if output.continuation_complete:
        return {"required": False, "cursor": None, "next_request_scope": None}
    return {
        "required": True,
        "cursor": output.continuation_cursor,
        "next_request_scope": "same_section_only",
    }


def _stable_hash(payload: dict[str, Any]) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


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


def accept_self(packet: SelfPacket, raw: object) -> AcceptedSelf:
    result = SelfSynthesis.model_validate(raw)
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
    for item in result.conflicts:
        if item.role != "tension" or not item.counterpoints:
            raise ValueError("invalid_self_conflict")
    for row in result.hypotheses + result.conflicts:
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
    return AcceptedSelf(packet, result.model_dump_json(), plan)


class SelfChapter(_SelfResponse):
    model_config = ConfigDict(str_strip_whitespace=False)
    _notes: tuple[str, ...] = PrivateAttr(default=())

    @property
    def review_notes(self) -> tuple[str, ...]:
        return self._notes

    version: Literal["self_chapter_v3"]
    key: str
    body: str = Field(min_length=1)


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
    ] = "self_chapter_v3_output"

    repair: ChapterRepair | None = None

    @property
    def input_bytes(self) -> int:
        return _input_bytes(self.messages())

    def messages(self) -> list[dict[str, str]]:
        if isinstance(self.source, SelfPacket) and self.key is None:
            prompt, payload = SYNTHESIS_V3, self.source.payload()
        elif isinstance(self.source, AcceptedSelf) and self.key is not None:
            payload = self_chapter(self.source, self.key)
            facts = cast(list[dict[str, object]], payload["facts"])
            if self.chapter_prompt in ("self_chapter_v3_depth", "self_chapter_v3_wording", "self_chapter_v3_output"):
                output_only = self.chapter_prompt == "self_chapter_v3_output"
                if output_only:
                    # Keep the input schema tag internal; the author only emits the chapter schema.
                    payload = {field: value for field, value in payload.items() if field != "version"}
                prompt = depth_prompt(self.key, output_only=output_only)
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
) -> AcceptedSelf | SelfChapter:
    """The caller sets the input budget after reserving output and provider overhead."""
    messages = request.messages()
    size = _input_bytes(messages)
    if type(limit_bytes) is not int or size > limit_bytes:
        failure = CapacityFailure(size, limit_bytes)
        record(failure)
        raise ValueError(failure.reason)
    if isinstance(request.source, SelfPacket):
        response = await provider.send_messages(messages=messages, schema=SelfSynthesis)
        return accept_self(request.source, response.model_dump())
    chapter = await provider.send_messages(
        messages=messages, schema=SelfChapter, decode=lambda response: decode_self_chapter(response, request.key)
    )
    try:
        chapter._notes = check_self_prose(chapter.body, request.source.packet.rows)
    except SelfRefusalError as exc:
        if rejected and exc.fact_key:
            # Resolve only against the author's projection. Never send the full snapshot key.
            fact = json.loads(dict(request.source.packet.rows)[exc.fact_key])
            local = cast(list[dict[str, str]], self_chapter(request.source, chapter.key)["facts"])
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


def decode_self_chapter(response: object, expected: str | None) -> SelfChapter:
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
        data = json.loads(content)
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
