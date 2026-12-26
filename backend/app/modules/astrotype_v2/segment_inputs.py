"""Build curated per-section render inputs for Astrotype v2 LLM segments."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.modules.astrotype_v2.llm_segments import AcceptedSelf

import json
import re
import secrets
from dataclasses import dataclass
from uuid import UUID

from app.chart_engine.ephemeris import DEFAULT_ORBS, PLANET_NAMES
from app.chart_engine.features import SIGN_ELEMENTS, SIGN_MODALITIES
from app.chart_engine.types import ZODIAC_SIGNS
from app.modules.astrotype_v2.outline import ReportOutlineV2, SectionPlanV2, accepts_self_core
from app.modules.astrotype_v2.schemas import SectionRenderInputV2, SectionThemeInputV2
from app.modules.astrotype_v2.synthesis import NatalSynthesisV2, SynthesisThemeV2, self_v3_links


def build_section_render_inputs_v2(
    *, outline: ReportOutlineV2, synthesis: NatalSynthesisV2
) -> list[SectionRenderInputV2]:
    """Create restricted render inputs only for grounded upper report sections."""

    themes_by_id = {theme.id: theme for theme in synthesis.dominant_themes}
    inputs: list[SectionRenderInputV2] = []
    for section in outline.sections:
        section_input = _build_section_input(
            section=section,
            outline=outline,
            synthesis=synthesis,
            themes_by_id=themes_by_id,
        )
        if section_input.evidence_ids:
            inputs.append(section_input)
    return inputs


def _build_section_input(
    *,
    section: SectionPlanV2,
    outline: ReportOutlineV2,
    synthesis: NatalSynthesisV2,
    themes_by_id: dict[str, SynthesisThemeV2],
) -> SectionRenderInputV2:
    owned_themes = [_theme_input(themes_by_id[theme_id]) for theme_id in section.owned_theme_ids]
    reference_themes = [_theme_input(themes_by_id[theme_id]) for theme_id in section.reference_theme_ids]
    section_evidence_ids = set(section.evidence_ids)
    if not section_evidence_ids:
        for theme_id in section.reference_theme_ids:
            section_evidence_ids.update(themes_by_id[theme_id].evidence_ids)

    return SectionRenderInputV2(
        chart_id=outline.chart_id,
        source_version=outline.source_version,
        section_id=section.id,
        section_title=section.title,
        section_purpose=section.purpose,
        owned_themes=owned_themes,
        reference_themes=reference_themes,
        forbidden_theme_ids=list(section.forbidden_theme_ids),
        evidence_ids=sorted(section_evidence_ids),
        already_explained={
            "owned_theme_ids": list(section.owned_theme_ids),
            "global_narrative_arc": outline.global_narrative_arc,
            "input_fact_keys_hash_source": list(synthesis.input_fact_keys),
        },
        style_contract=_style_contract(),
        depth_contract=_depth_contract(),
        continuation_policy=_continuation_policy(section.id),
    )


def _theme_input(theme: SynthesisThemeV2) -> SectionThemeInputV2:
    return SectionThemeInputV2(
        id=theme.id,
        title=theme.title,
        summary=theme.summary,
        fact_keys=list(theme.fact_keys),
        evidence_ids=list(theme.evidence_ids),
        weight=theme.weight,
        confidence=theme.confidence,
        polarity=theme.polarity,
        fact_type=theme.fact_type,
        psychological_mechanism=theme.psychological_mechanism,
        lived_manifestation=theme.lived_manifestation,
        inner_tension=theme.inner_tension,
        protective_strategy=theme.protective_strategy,
        immature_expression=theme.immature_expression,
        mature_expression=theme.mature_expression,
        integration_question=theme.integration_question,
        evidence_strength=theme.evidence_strength,
        contradictions=list(theme.contradictions),
        compensations=list(theme.compensations),
    )


def _style_contract() -> dict[str, object]:
    return {
        "language": "ru",
        "tone": "dense, specific, human, non-fatalistic",
        "format": "structured JSON only; no markdown",
        "boundaries": [
            "write only the requested upper personality section",
            "do not render deterministic lower calculation tables or infographic data",
            "do not mention excluded typology systems, labels or function taxonomies",
        ],
    }


def _depth_contract() -> dict[str, object]:
    return {
        "mode": "expanded_section",
        "coverage": "cover every owned theme and evidence id with developed prose",
        "technical_emptiness_floor": {"paragraphs": 3, "words": 80},
        "section_targets": {
            "core_pattern": {"words": "450-700", "paragraphs": "4-6"},
            "other_upper_sections": {"words": "300-500", "paragraphs": "3-5"},
        },
        "required_moves": [
            "central formula",
            "psychological mechanism",
            "lived manifestation",
            "inner tension or polarity",
            "protective or shadow strategy",
            "mature integrated expression",
            "soft self-check or integration cue",
        ],
        "quality": [
            "write a deep psychological reading of one section, not a broad overview",
            "explain the inner mechanism, not a generic horoscope claim",
            "do not structure prose as a placement or aspect summary",
            "use reference themes only for continuity and do not expand forbidden themes",
            "preserve long valid prose when it is grounded and coherent",
        ],
    }


def _continuation_policy(section_id: str) -> dict[str, object]:
    return {
        "continuation_supported": True,
        "retry_scope": "section_only",
        "section_id": section_id,
        "if_cut": "persist completed part and continue the same section without adding new facts",
    }


_BODIES = frozenset((*PLANET_NAMES, "MC", "Ascendant"))
_FIELDS = {"sign", "house", "retrograde", "sign_degree", "longitude"}


@dataclass(frozen=True, slots=True)
class SelfPacket:
    snapshot_id: UUID
    scope: str
    rows: tuple[tuple[str, str], ...]
    limits: tuple[tuple[str, str], ...]

    @property
    def refs(self) -> dict[str, str]:
        return {f"{self.scope}_{n}": key for n, (key, _) in enumerate(self.rows)}

    def payload(self) -> dict[str, object]:
        return {
            "version": "self_input_v3",
            "facts": [{"ref": ref, **json.loads(raw)} for ref, (_, raw) in zip(self.refs, self.rows, strict=True)],
            "limits": [{"body": body, "unavailable": field} for body, field in self.limits],
            "units": {
                "longitude": "degrees 0..360",
                "sign_degree": "degrees 0..30",
                "orb": "degrees",
                "share": "fraction 0..1",
            },
        }


def _placement(prop: str, value: object) -> bool:
    if prop == "sign":
        return isinstance(value, str) and value in ZODIAC_SIGNS
    if prop == "house":
        return type(value) is int and 1 <= value <= 12
    if prop == "retrograde":
        return type(value) is bool
    return (
        prop in ("longitude", "sign_degree")
        and isinstance(value, (int, float))
        and not isinstance(value, bool)
        and 0 <= value < (360 if prop == "longitude" else 30)
    )


def self_packet(
    snapshot_id: UUID,
    claims: dict[str, object],
    limitations: tuple[str, ...],
    *,
    scope: str | None = None,
    proof_snapshot: dict[str, object] | None = None,
) -> SelfPacket:
    """Project admitted S02 values, never recursively copy the chart or private proof."""
    if scope is not None and not re.fullmatch("[a-f0-9]{16}", scope):
        raise ValueError("invalid_self_scope")
    proofs = (proof_snapshot or {}).get("proofs")

    def composition(key: str) -> object:
        item = proofs.get(key) if isinstance(proofs, dict) else None
        return item.get("value") if isinstance(item, dict) and item.get("status") == "stable" else None

    rows: dict[str, str] = {}
    pairs: dict[str, object] = {}
    for key, value in claims.items():
        body, _, prop = key.rpartition(".")
        if body in _BODIES and _placement(prop, value):
            rows[key] = json.dumps({"body": body, "property": prop, "value": value})
        elif prop in ("aspect", "orb_degrees", "applying") and ":" in body:
            pairs[key] = value
        elif prop == "share" and isinstance(value, (int, float)) and not isinstance(value, bool) and 0 < value <= 1:
            category, _, group = body.partition(":")
            members = composition(body + ".members")
            population = composition(category + ".population")
            if not isinstance(members, list) or not isinstance(population, list) or not population:
                continue
            if not all(isinstance(x, str) and x in PLANET_NAMES for x in members + population):
                continue
            if (
                set(population) != set(PLANET_NAMES)
                or len(population) != len(set(population))
                or len(members) != len(set(members))
            ):
                continue
            if not set(members) <= set(population) or round(len(members) / len(population), 3) != value:
                continue
            if group not in _GROUPS.get(category, set()):
                continue
            rows[key] = json.dumps(
                {
                    "category": category,
                    "group": group,
                    "share": value,
                    "members": sorted(members),
                    "population": sorted(population),
                    "emphasis": True if claims.get(body + ".emphasis") is True else None,
                }
            )
    for link in self_v3_links(pairs):
        if link.reason not in ("invalid_orb", "outside_orb"):
            rows[link.source] = json.dumps(
                {
                    "participants": link.participants,
                    "aspect": link.aspect,
                    "orb": link.orb,
                    "limit": DEFAULT_ORBS[link.aspect],
                    "applying": link.applying,
                }
            )
    if not accepts_self_core({k: claims.get(k, True) for k in rows if not k.endswith(".aspect")} | pairs):
        raise ValueError("birth_time_insufficient_core")
    limits = set()
    for name in limitations:
        if isinstance(name, str):
            body, _, field = name.rpartition(".")
            if body in _BODIES and field in _FIELDS:
                limits.add((body, field))
    return SelfPacket(snapshot_id, scope or secrets.token_hex(8), tuple(sorted(rows.items())), tuple(sorted(limits)))


_GROUPS = {
    "element": set(SIGN_ELEMENTS.values()),
    "modality": set(SIGN_MODALITIES.values()),
    "house": {str(x) for x in range(1, 13)},
}


def self_chapter(accepted: AcceptedSelf, key: str) -> dict[str, object]:
    """Use chapter-local numbering so changes elsewhere cannot shift the author's input."""
    from app.modules.astrotype_v2.llm_segments import SelfSynthesis

    if key not in accepted.plan.keys:
        raise ValueError("unknown_self_chapter")
    chapter = accepted.plan.chapters[accepted.plan.keys.index(key)]
    result = SelfSynthesis.model_validate_json(accepted.synthesis_json)
    hints = {item.idea: item for item in result.hypotheses + result.conflicts}
    facts = dict(accepted.packet.rows)
    refs = accepted.packet.refs
    used: dict[str, str] = {}
    materials = []
    for idea in chapter.ideas:
        hint = hints[idea.conclusion]
        if hint.role != idea.role:
            raise ValueError("inconsistent_self_role")
        for ref in hint.supports + hint.counterpoints:
            used.setdefault(ref, f"f{len(used) + 1}")
        materials.append(
            {
                "suggestion": hint.idea,
                "limits": hint.limits,
                "supports": [used[x] for x in hint.supports],
                "counterpoints": [used[x] for x in hint.counterpoints],
            }
        )
    local = [{"ref": label, **json.loads(facts[refs[ref]])} for ref, label in used.items()]
    bodies = {name for row in local for name in (row.get("participants") or [row.get("body")])}
    return {
        "version": "self_author_input_v3",
        "key": key,
        "title": chapter.topic.title,
        "question": chapter.topic.question,
        "facts": local,
        "materials": materials,
        "limits": [{"body": body, "unavailable": field} for body, field in accepted.packet.limits if body in bodies],
    }
