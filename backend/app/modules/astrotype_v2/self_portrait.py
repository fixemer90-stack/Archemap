"""Private whole-person reading, distinct from the versioned E29 response."""

from typing import Literal

from pydantic import Field, field_validator

from app.modules.astrotype_v2.llm_segments import AcceptedSelf, SelfHypothesis, _checked_plan, _SelfResponse
from app.modules.astrotype_v2.outline import SELF_V3, self_role_for_chapter
from app.modules.astrotype_v2.segment_inputs import SelfPacket


def _validate_text(value: str) -> str:
    return SelfHypothesis.validate_prose(value)


class Thread(_SelfResponse):
    id: str = Field(min_length=1)
    idea: str = Field(min_length=1)
    supports: list[str] = Field(min_length=1)
    counterpoints: list[str]
    limits: str

    _text = field_validator("id", "idea", "limits")(_validate_text)


class Angle(_SelfResponse):
    key: str
    idea: str = Field(min_length=1)
    threads: list[str] = Field(min_length=1)


class Portrait(_SelfResponse):
    version: Literal["self_portrait_v1"]
    portrait: str = Field(min_length=1)
    threads: list[Thread]
    chapter_plan: list[Angle]

    _text = field_validator("portrait")(_validate_text)


def accept_portrait(packet: SelfPacket, raw: object, *, revised: bool = False) -> AcceptedSelf:
    result = Portrait.model_validate(raw)
    threads = {t.id: t for t in result.threads}
    if len(threads) != len(result.threads) or tuple(a.key for a in result.chapter_plan) != tuple(
        t.key for t in SELF_V3
    ):
        raise ValueError("invalid_portrait_plan")
    refs = packet.refs
    if packet.scope in result.portrait:
        raise ValueError("inline_reference")
    for t in threads.values():
        used = t.supports + t.counterpoints
        if (
            len(set(used)) != len(used)
            or not refs.keys() >= set(used)
            or all(refs[v].endswith(".share") for v in t.supports)
        ):
            raise ValueError("invalid_self_reference")
        if any(packet.scope in value for value in (t.id, t.idea, t.limits)):
            raise ValueError("inline_reference")
    hypotheses = []
    for angle in result.chapter_plan:
        if len(set(angle.threads)) != len(angle.threads) or not threads.keys() >= set(angle.threads):
            raise ValueError("invalid_portrait_thread")
        selected = [threads[key] for key in angle.threads]
        # Count each fact once. Opposing readings remain visible in the original threads.
        supports = dict.fromkeys(ref for line in selected for ref in line.supports)
        counters = dict.fromkeys(ref for line in selected for ref in line.counterpoints if ref not in supports)
        hypotheses.append(
            SelfHypothesis(
                role=self_role_for_chapter(angle.key),
                idea=angle.idea,
                supports=list(supports),
                counterpoints=list(counters),
                limits=" ".join(t.limits for t in selected).strip() or "—",
            )
        )
    # Reuse the same evidence/ownership checks; never persist this compatibility projection.
    return AcceptedSelf(packet, result.model_dump_json(), _checked_plan(packet, hypotheses, []), revised)


def portrait_context(accepted: AcceptedSelf) -> dict[str, object]:
    import json

    packet = accepted.packet
    raw = json.loads(accepted.synthesis_json)
    if accept_portrait(packet, raw, revised=accepted.revised) != accepted:
        raise ValueError("self_synthesis_mismatch")
    labels = {ref: f"f{i}" for i, ref in enumerate(packet.refs, 1)}
    payload = packet.payload()
    payload.pop("version")
    raw.pop("version")
    for thread in raw["threads"]:
        for field in ("supports", "counterpoints"):
            thread[field] = [labels[r] for r in thread[field]]
    payload["facts"] = [{"ref": f"f{i}", **json.loads(row)} for i, (_, row) in enumerate(packet.rows, 1)]
    return {**payload, **raw}


def author_context(accepted: AcceptedSelf, key: str) -> dict[str, object]:
    from typing import cast

    if key not in accepted.plan.keys:
        raise ValueError("unknown_self_chapter")
    index = accepted.plan.keys.index(key)
    raw = portrait_context(accepted)
    return {
        **raw,
        "key": key,
        "title": accepted.plan.chapters[index].topic.title,
        "priority": cast(list[object], raw["chapter_plan"])[index],
    }
