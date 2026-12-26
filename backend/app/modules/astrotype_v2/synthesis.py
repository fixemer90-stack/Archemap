# ruff: noqa: E501,RUF001
"""Deterministic synthesis builders for Astrotype v2 natal facts."""

from __future__ import annotations

import math
import uuid
from dataclasses import dataclass, field
from fractions import Fraction
from typing import Any

from app.chart_engine.ephemeris import DEFAULT_ORBS, PLANET_NAMES
from app.modules.astrotype_v2 import models

SYNTHESIS_CONTRACT_VERSION = "natal_synthesis_v2"

_SECTION_BY_HINT = {
    "identity": "core_pattern",
    "core": "core_pattern",
    "mind": "perception_and_mind",
    "perception": "perception_and_mind",
    "emotional": "emotional_regulation",
    "emotional_regulation": "emotional_regulation",
    "agency": "agency_and_desire",
    "desire": "agency_and_desire",
    "relationships": "relationships_and_intimacy",
    "relationship": "relationships_and_intimacy",
    "intimacy": "relationships_and_intimacy",
    "growth": "growth_vector",
}

_SECTION_BY_BODY = {
    "sun": "core_pattern",
    "ascendant": "core_pattern",
    "mercury": "perception_and_mind",
    "moon": "emotional_regulation",
    "mars": "agency_and_desire",
    "venus": "relationships_and_intimacy",
    "jupiter": "growth_vector",
    "saturn": "growth_vector",
    "uranus": "growth_vector",
    "neptune": "growth_vector",
    "pluto": "growth_vector",
}

_BALANCE_SECTION_ROTATION = (
    "core_pattern",
    "agency_and_desire",
    "emotional_regulation",
    "perception_and_mind",
)

_TENSION_POLARITIES = {"tension", "challenge", "conflict", "friction"}
_RESOURCE_POLARITIES = {"resource", "gift", "support", "strength"}
_GROWTH_POLARITIES = {"growth", "development", "vector"}


@dataclass(frozen=True, slots=True)
class SynthesisThemeV2:
    """One deterministic theme derived from one or more persisted natal facts."""

    id: str
    title: str
    summary: str
    primary_section: str
    fact_keys: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    weight: float
    confidence: float
    polarity: str | None = None
    fact_type: str | None = None
    psychological_mechanism: str | None = None
    lived_manifestation: str | None = None
    inner_tension: str | None = None
    protective_strategy: str | None = None
    immature_expression: str | None = None
    mature_expression: str | None = None
    integration_question: str | None = None
    evidence_strength: str | None = None
    contradictions: tuple[str, ...] = ()
    compensations: tuple[str, ...] = ()

    def to_payload(self) -> dict[str, Any]:
        """Return a stable JSON-serializable representation."""

        return {
            "id": self.id,
            "title": self.title,
            "summary": self.summary,
            "primary_section": self.primary_section,
            "fact_keys": list(self.fact_keys),
            "evidence_ids": list(self.evidence_ids),
            "weight": self.weight,
            "confidence": self.confidence,
            "polarity": self.polarity,
            "fact_type": self.fact_type,
            "psychological_mechanism": self.psychological_mechanism,
            "lived_manifestation": self.lived_manifestation,
            "inner_tension": self.inner_tension,
            "protective_strategy": self.protective_strategy,
            "immature_expression": self.immature_expression,
            "mature_expression": self.mature_expression,
            "integration_question": self.integration_question,
            "evidence_strength": self.evidence_strength,
            "contradictions": list(self.contradictions),
            "compensations": list(self.compensations),
        }


@dataclass(frozen=True, slots=True)
class NatalSynthesisV2:
    """Side-effect-free synthesis contract built before report outlining."""

    chart_id: uuid.UUID
    source_version: str
    dominant_themes: tuple[SynthesisThemeV2, ...]
    tensions: tuple[SynthesisThemeV2, ...] = field(default_factory=tuple)
    resources: tuple[SynthesisThemeV2, ...] = field(default_factory=tuple)
    growth_vectors: tuple[SynthesisThemeV2, ...] = field(default_factory=tuple)
    input_fact_keys: list[str] = field(default_factory=list)
    contract_version: str = SYNTHESIS_CONTRACT_VERSION

    def to_payload(self) -> dict[str, Any]:
        """Return a stable JSON-serializable representation for persistence/debugging."""

        return {
            "contract_version": self.contract_version,
            "chart_id": str(self.chart_id),
            "source_version": self.source_version,
            "input_fact_keys": list(self.input_fact_keys),
            "dominant_themes": [theme.to_payload() for theme in self.dominant_themes],
            "tensions": [theme.to_payload() for theme in self.tensions],
            "resources": [theme.to_payload() for theme in self.resources],
            "growth_vectors": [theme.to_payload() for theme in self.growth_vectors],
        }


def build_natal_synthesis_v2(
    *,
    chart_id: uuid.UUID,
    facts: list[models.NatalFact] | tuple[models.NatalFact, ...],
    source_version: str = "v2.0",
) -> NatalSynthesisV2:
    """Build a deterministic synthesis from persisted natal facts.

    S01 intentionally keeps this builder side-effect-free: callers can persist
    the returned payload in ``models.NatalSynthesis`` after DB orchestration.
    """

    themes = tuple(_theme_from_fact(fact) for fact in sorted(facts, key=_fact_sort_key))
    dominant_themes = tuple(sorted(themes, key=_theme_sort_key))

    tensions = tuple(theme for theme in dominant_themes if (theme.polarity or "").lower() in _TENSION_POLARITIES)
    resources = tuple(theme for theme in dominant_themes if (theme.polarity or "").lower() in _RESOURCE_POLARITIES)
    growth_vectors = tuple(
        theme
        for theme in dominant_themes
        if (theme.polarity or "").lower() in _GROWTH_POLARITIES or theme.primary_section == "growth_vector"
    )

    return NatalSynthesisV2(
        chart_id=chart_id,
        source_version=source_version,
        dominant_themes=dominant_themes,
        tensions=tensions,
        resources=resources,
        growth_vectors=growth_vectors,
        input_fact_keys=sorted(fact.fact_key for fact in facts),
    )


def build_natal_synthesis_row(
    *,
    chart_id: uuid.UUID,
    facts: list[models.NatalFact] | tuple[models.NatalFact, ...],
    facts_version: str,
    source_version: str = "v2.0",
) -> models.NatalSynthesis:
    """Build an ORM row containing the deterministic synthesis payload."""

    synthesis = build_natal_synthesis_v2(chart_id=chart_id, facts=facts, source_version=source_version)
    return models.NatalSynthesis(
        chart_id=chart_id,
        status="ready",
        facts_version=facts_version,
        payload=synthesis.to_payload(),
        source_version=source_version,
    )


def _theme_from_fact(fact: models.NatalFact) -> SynthesisThemeV2:
    section = _section_for_fact(fact)
    evidence_ids = _evidence_ids_from_fact(fact)
    fact_keys = (fact.fact_key,)
    depth = _depth_payload_from_fact(fact=fact, section=section)
    return SynthesisThemeV2(
        id=f"theme:{fact.section_hint or fact.fact_type}:{fact.fact_key}",
        title=fact.title,
        summary=fact.summary,
        primary_section=section,
        fact_keys=fact_keys,
        evidence_ids=evidence_ids,
        weight=round(float(fact.weight), 6),
        confidence=round(float(fact.confidence), 6),
        polarity=fact.polarity,
        fact_type=fact.fact_type,
        psychological_mechanism=depth["psychological_mechanism"],
        lived_manifestation=depth["lived_manifestation"],
        inner_tension=depth["inner_tension"],
        protective_strategy=depth["protective_strategy"],
        immature_expression=depth["immature_expression"],
        mature_expression=depth["mature_expression"],
        integration_question=depth["integration_question"],
        evidence_strength=depth["evidence_strength"],
        contradictions=tuple(depth["contradictions"]),
        compensations=tuple(depth["compensations"]),
    )


def _section_for_fact(fact: models.NatalFact) -> str:
    raw_hint = (fact.section_hint or "").strip().lower()
    if raw_hint in _SECTION_BY_HINT:
        return _SECTION_BY_HINT[raw_hint]

    fact_key = fact.fact_key.lower()
    if raw_hint in {"placements", "aspects"} or fact.fact_type in {"placement", "aspect"}:
        for body, section in _SECTION_BY_BODY.items():
            if f":{body}:" in fact_key or fact_key.endswith(f":{body}") or fact_key.startswith(f"{body}:"):
                return section
        if raw_hint == "aspects" or fact.fact_type == "aspect":
            return "growth_vector"

    if raw_hint == "patterns" or fact.fact_type == "pattern":
        return "growth_vector"

    if raw_hint == "balances" or fact.fact_type == "balance":
        return _section_for_balance_fact(fact.fact_key)

    return _SECTION_BY_HINT.get((fact.fact_type or "").strip().lower(), "core_pattern")


def _section_for_balance_fact(fact_key: str) -> str:
    bucket = sum(ord(char) for char in fact_key) % len(_BALANCE_SECTION_ROTATION)
    return _BALANCE_SECTION_ROTATION[bucket]


def _evidence_ids_from_fact(fact: models.NatalFact) -> tuple[str, ...]:
    raw_evidence = fact.payload.get("evidence_ids") if isinstance(fact.payload, dict) else None
    if isinstance(raw_evidence, list):
        return tuple(sorted(str(item) for item in raw_evidence))
    if isinstance(raw_evidence, str):
        return (raw_evidence,)
    return (f"fact:{fact.fact_key}",)


def _fact_sort_key(fact: models.NatalFact) -> tuple[str, str, str]:
    return (fact.fact_type, fact.section_hint or "", fact.fact_key)


def _theme_sort_key(theme: SynthesisThemeV2) -> tuple[float, str]:
    return (-theme.weight, theme.id)


def _depth_payload_from_fact(*, fact: models.NatalFact, section: str) -> dict[str, Any]:
    payload = fact.payload if isinstance(fact.payload, dict) else {}
    depth_candidate = payload.get("depth")
    raw_depth: dict[str, Any] = depth_candidate if isinstance(depth_candidate, dict) else {}
    mechanism = _payload_text(raw_depth, "psychological_mechanism") or _default_mechanism(fact=fact, section=section)
    manifestation = _payload_text(raw_depth, "lived_manifestation") or _default_manifestation(
        fact=fact, section=section
    )
    tension = _payload_text(raw_depth, "inner_tension") or _default_tension(fact=fact)
    protection = _payload_text(raw_depth, "protective_strategy") or _default_protection(fact=fact)
    immature = _payload_text(raw_depth, "immature_expression") or _default_immature(fact=fact)
    mature = _payload_text(raw_depth, "mature_expression") or _default_mature(fact=fact)
    question = _payload_text(raw_depth, "integration_question") or _default_question(section=section)
    return {
        "psychological_mechanism": mechanism,
        "lived_manifestation": manifestation,
        "inner_tension": tension,
        "protective_strategy": protection,
        "immature_expression": immature,
        "mature_expression": mature,
        "integration_question": question,
        "evidence_strength": _evidence_strength(fact.confidence),
        "contradictions": _payload_list(raw_depth, "contradictions"),
        "compensations": _payload_list(raw_depth, "compensations"),
    }


def _payload_text(payload: dict[str, Any], key: str) -> str | None:
    value = payload.get(key)
    if isinstance(value, str) and value.strip():
        return value.strip()
    return None


def _payload_list(payload: dict[str, Any], key: str) -> list[str]:
    value = payload.get(key)
    if isinstance(value, list):
        return [str(item).strip() for item in value if str(item).strip()]
    return []


def _default_mechanism(*, fact: models.NatalFact, section: str) -> str:
    return f"{fact.title} описывает внутренний механизм раздела {section}: как человек выбирает опору, фокус и способ реагирования."


def _default_manifestation(*, fact: models.NatalFact, section: str) -> str:
    return f"В жизни это проявляется через повторяющийся сценарий раздела {section}, где тема {fact.title} заметна в решениях, темпе и контакте с реальностью."


def _default_tension(*, fact: models.NatalFact) -> str:
    if (fact.polarity or "").lower() in _TENSION_POLARITIES:
        return f"Напряжение темы {fact.title} возникает между потребностью в защите и необходимостью оставаться включённым."
    return f"Внутренняя полярность темы {fact.title} связана с балансом привычной защиты и более зрелого способа выражения."


def _default_protection(*, fact: models.NatalFact) -> str:
    return f"Защитная стратегия может превращать {fact.title} в контроль, избегание или чрезмерную компенсацию под давлением."


def _default_immature(*, fact: models.NatalFact) -> str:
    return f"В незрелом выражении {fact.title} звучит как автоматическая реакция, а не свободный выбор."


def _default_mature(*, fact: models.NatalFact) -> str:
    return (
        f"В зрелом выражении {fact.title} становится осознанным ресурсом, который помогает действовать мягче и точнее."
    )


def _default_question(*, section: str) -> str:
    return f"Какой маленький выбор в разделе {section} помогает перейти от защиты к более зрелому выражению?"


def _evidence_strength(confidence: float) -> str:
    if confidence >= 0.85:
        return "strong"
    if confidence >= 0.6:
        return "medium"
    return "supporting"


@dataclass(frozen=True, slots=True)
class SelfLinkV3:
    participants: tuple[str, str]
    aspect: str
    orb: float | None
    applying: bool | None

    @property
    def reason(self) -> str:
        if self.orb is None:
            return "unknown"
        if not math.isfinite(self.orb) or self.orb < 0:
            return "invalid_orb"
        limit = DEFAULT_ORBS[self.aspect]
        if self.orb > limit:
            return "outside_orb"
        return "boundary" if self.orb == limit else "within"

    @property
    def source(self) -> str:
        return ":".join(self.participants) + ".aspect"


def self_v3_links(claims: dict[str, object]) -> tuple[SelfLinkV3, ...]:
    """Consume only S02 admitted claims, never the private proof snapshot."""
    pairs: dict[tuple[str, str], dict[str, object]] = {}
    for key, value in claims.items():
        pair, _, prop = key.rpartition(".")
        if prop not in {"aspect", "orb_degrees", "applying"}:
            continue
        left, _, right = pair.partition(":")
        if left not in PLANET_NAMES or right not in PLANET_NAMES or left == right:
            raise ValueError("invalid_pair")
        fields = pairs.setdefault((min(left, right), max(left, right)), {})
        if prop == "orb_degrees" and type(value) not in (int, float):
            raise ValueError("invalid_orb")
        if prop == "applying" and type(value) is not bool:
            raise ValueError("invalid_direction")
        if prop in fields and fields[prop] != value:
            raise ValueError("conflicting_pair")
        fields[prop] = value
    links = []
    for participants, fields in sorted(pairs.items()):
        kind = fields.get("aspect")
        if not isinstance(kind, str) or kind not in DEFAULT_ORBS:
            raise ValueError("invalid_aspect")
        orb = fields.get("orb_degrees")
        direction = fields.get("applying")
        links.append(
            SelfLinkV3(
                participants,
                kind,
                float(orb) if isinstance(orb, (int, float)) else None,
                direction if isinstance(direction, bool) else None,
            )
        )
    return tuple(links)


@dataclass(frozen=True, slots=True)
class SelfGroupV3:
    counter: tuple[str, ...]
    support: tuple[str, ...]
    links: tuple[SelfLinkV3, ...]
    derived: tuple[str, ...]
    configurations: tuple[tuple[str, ...], ...]
    excluded: tuple[tuple[str, str], ...]
    version: str = "self_signals_v1"

    @property
    def relative_orb(self) -> Fraction | None:
        return min(
            (
                Fraction(str(link.orb)) / Fraction(str(DEFAULT_ORBS[link.aspect]))
                for link in self.links
                if link.source in self.support and link.orb is not None
            ),
            default=None,
        )

    @property
    def independent(self) -> int:
        # A body placement is one source, even if several properties are used.
        return len({key.rpartition(".")[0] for key in self.support})


def _signal_key(key: str) -> str:
    pair, _, prop = key.rpartition(".")
    if prop == "aspect":
        return ":".join(sorted(pair.split(":"))) + ".aspect"
    return key


def self_v3_group(
    claims: dict[str, object],
    support: tuple[str, ...],
    *,
    counter: tuple[str, ...] = (),
    configurations: tuple[tuple[str, ...], ...] = (),
) -> SelfGroupV3:
    """Resolve thematic references against a single S02 admission, not caller weights."""
    links = {link.source: link for link in self_v3_links(claims)}
    accepted: set[str] = set()
    derived: set[str] = set()
    excluded: dict[str, str] = {}
    positive = set(map(_signal_key, support))
    opposite = set(map(_signal_key, counter))
    if positive & opposite:
        raise ValueError("overlapping_sources")
    for key in positive | opposite:
        body, _, prop = key.rpartition(".")
        if key in links:
            reason = links[key].reason
            if reason in {"invalid_orb", "outside_orb"}:
                excluded[key] = reason
            else:
                accepted.add(key)
        elif claims.get(key) is None:
            excluded[key] = "not_admitted"
        elif prop in {"share", "emphasis"}:
            derived.add(key)
        elif body in (*PLANET_NAMES, "Ascendant", "MC") and prop in {
            "sign",
            "house",
            "retrograde",
            "longitude",
            "sign_degree",
        }:
            accepted.add(key)
        else:
            excluded[key] = "not_primary"
    patterns = {tuple(sorted(set(map(_signal_key, row)))) for row in configurations}
    return SelfGroupV3(
        support=tuple(sorted(accepted & positive)),
        counter=tuple(sorted(accepted & opposite)),
        links=tuple(links[k] for k in sorted(accepted & links.keys())),
        derived=tuple(sorted(derived)),
        configurations=tuple(sorted(row for row in patterns if row and accepted.issuperset(row))),
        excluded=tuple(sorted(excluded.items())),
    )


def leading_self_v3(groups: dict[str, SelfGroupV3]) -> dict[str, SelfGroupV3]:
    """One theme. IDs are opaque; unknown precision cannot settle a tie."""
    count = max((group.independent for group in groups.values()), default=0)
    if not count:
        return {}
    candidates = {key: g for key, g in groups.items() if g.independent == count}
    closest = min((ratio for g in candidates.values() if (ratio := g.relative_orb) is not None), default=None)
    return {key: g for key, g in candidates.items() if g.relative_orb in (None, closest)}


def self_v3_by_participant(claims: dict[str, object], body: str) -> dict[str, SelfGroupV3]:
    """Structural groups only. A geometric aspect does not imply a psychological conflict."""
    sources: dict[str, list[str]] = {}
    for link in self_v3_links(claims):
        if body in link.participants:
            sources.setdefault(link.aspect, []).append(link.source)
    return {kind: self_v3_group(claims, tuple(keys)) for kind, keys in sources.items()}
