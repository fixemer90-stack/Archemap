"""Deterministic outline planning for Astrotype v2 natal reports."""

from __future__ import annotations

import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Literal

from pydantic import TypeAdapter

from app.modules.astrotype_v2 import models
from app.modules.astrotype_v2.interval_admission import Admission
from app.modules.astrotype_v2.synthesis import NatalSynthesisV2, SynthesisThemeV2, self_v3_group

OUTLINE_CONTRACT_VERSION = "report_outline_v2"
DEBUG_OUTLINE_CONTRACT_VERSION = "report_outline_debug_v2"

SECTION_ORDER = [
    "core_pattern",
    "perception_and_mind",
    "emotional_regulation",
    "agency_and_desire",
    "relationships_and_intimacy",
    "growth_vector",
]

_SECTION_META = {
    "core_pattern": ("Ядро личности", "Explain the central personality pattern and dominant chart logic."),
    "perception_and_mind": ("Мышление и восприятие", "Explain mental style, attention and interpretation filters."),
    "emotional_regulation": ("Эмоциональная регуляция", "Explain emotional rhythm, sensitivity and inner regulation."),
    "agency_and_desire": ("Воля и действие", "Explain action style, desire, initiative and embodiment."),
    "relationships_and_intimacy": ("Близость и отношения", "Explain attachment, closeness and relational dynamics."),
    "growth_vector": ("Вектор роста", "Explain development tasks, integration and mature expression."),
}

_REFERENCE_NEIGHBORS = {
    "core_pattern": ("perception_and_mind", "emotional_regulation"),
    "perception_and_mind": ("core_pattern", "agency_and_desire"),
    "emotional_regulation": ("core_pattern", "relationships_and_intimacy"),
    "agency_and_desire": ("perception_and_mind", "growth_vector"),
    "relationships_and_intimacy": ("emotional_regulation", "growth_vector"),
    "growth_vector": ("agency_and_desire", "relationships_and_intimacy"),
}


@dataclass(frozen=True, slots=True)
class ThemeClusterV2:
    """Scored group of themes owned by one report section."""

    section_id: str
    theme_ids: tuple[str, ...]
    evidence_ids: tuple[str, ...]
    score: float

    def to_payload(self) -> dict[str, Any]:
        return {
            "section_id": self.section_id,
            "theme_ids": list(self.theme_ids),
            "evidence_ids": list(self.evidence_ids),
            "score": self.score,
        }


@dataclass(frozen=True, slots=True)
class SectionPlanV2:
    """Theme ownership and grounding contract for one report section."""

    id: str
    title: str
    purpose: str
    owned_theme_ids: list[str]
    reference_theme_ids: list[str]
    forbidden_theme_ids: list[str]
    evidence_ids: list[str]
    reference_evidence_ids: list[str]
    grounding_status: str

    def to_payload(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "purpose": self.purpose,
            "owned_theme_ids": list(self.owned_theme_ids),
            "reference_theme_ids": list(self.reference_theme_ids),
            "forbidden_theme_ids": list(self.forbidden_theme_ids),
            "evidence_ids": list(self.evidence_ids),
            "reference_evidence_ids": list(self.reference_evidence_ids),
            "grounding_status": self.grounding_status,
            "owned_evidence_count": len(self.evidence_ids),
            "reference_evidence_count": len(self.reference_evidence_ids),
        }


@dataclass(frozen=True, slots=True)
class ReportOutlineV2:
    """Deterministic anti-duplication outline for v2 section generation."""

    chart_id: uuid.UUID
    source_version: str
    sections: tuple[SectionPlanV2, ...]
    theme_clusters: tuple[ThemeClusterV2, ...]
    section_keys: list[str]
    global_narrative_arc: str
    contract_version: str = OUTLINE_CONTRACT_VERSION

    def to_payload(self) -> dict[str, Any]:
        return {
            "contract_version": self.contract_version,
            "chart_id": str(self.chart_id),
            "source_version": self.source_version,
            "section_keys": list(self.section_keys),
            "global_narrative_arc": self.global_narrative_arc,
            "theme_clusters": [cluster.to_payload() for cluster in self.theme_clusters],
            "sections": [section.to_payload() for section in self.sections],
        }


def score_theme_clusters(synthesis: NatalSynthesisV2) -> tuple[ThemeClusterV2, ...]:
    """Group synthesized themes by owning section and score each group deterministically."""

    clusters: list[ThemeClusterV2] = []
    for section_id in SECTION_ORDER:
        themes = tuple(theme for theme in synthesis.dominant_themes if theme.primary_section == section_id)
        theme_ids = tuple(theme.id for theme in sorted(themes, key=_theme_rank_key))
        evidence_ids = tuple(sorted({evidence_id for theme in themes for evidence_id in theme.evidence_ids}))
        score = round(sum(theme.weight for theme in themes), 6)
        clusters.append(
            ThemeClusterV2(
                section_id=section_id,
                theme_ids=theme_ids,
                evidence_ids=evidence_ids,
                score=score,
            )
        )
    return tuple(clusters)


def build_report_outline_v2(*, synthesis: NatalSynthesisV2, source_version: str = "v2.0") -> ReportOutlineV2:
    """Build ownership/reference/forbidden section plans from deterministic synthesis."""

    clusters = score_theme_clusters(synthesis)
    themes_by_id = {theme.id: theme for theme in synthesis.dominant_themes}
    themes_by_section = _themes_by_section(synthesis.dominant_themes)
    all_theme_ids = sorted(themes_by_id)

    sections: list[SectionPlanV2] = []
    for section_id in SECTION_ORDER:
        owned_theme_ids = [theme.id for theme in sorted(themes_by_section.get(section_id, ()), key=_theme_rank_key)]
        reference_theme_ids = _reference_theme_ids(section_id, themes_by_section)
        forbidden_theme_ids = [
            theme_id for theme_id in all_theme_ids if theme_id not in set(owned_theme_ids) | set(reference_theme_ids)
        ]
        evidence_ids = sorted(
            {evidence_id for theme_id in owned_theme_ids for evidence_id in themes_by_id[theme_id].evidence_ids}
        )
        reference_evidence_ids = sorted(
            {evidence_id for theme_id in reference_theme_ids for evidence_id in themes_by_id[theme_id].evidence_ids}
        )
        grounding_status = _grounding_status(
            owned_evidence_ids=evidence_ids,
            reference_evidence_ids=reference_evidence_ids,
        )
        title, purpose = _SECTION_META[section_id]
        sections.append(
            SectionPlanV2(
                id=section_id,
                title=title,
                purpose=purpose,
                owned_theme_ids=owned_theme_ids,
                reference_theme_ids=reference_theme_ids,
                forbidden_theme_ids=forbidden_theme_ids,
                evidence_ids=evidence_ids,
                reference_evidence_ids=reference_evidence_ids,
                grounding_status=grounding_status,
            )
        )

    return ReportOutlineV2(
        chart_id=synthesis.chart_id,
        source_version=source_version,
        sections=tuple(sections),
        theme_clusters=clusters,
        section_keys=[section.id for section in sections if section.grounding_status != "skipped"],
        global_narrative_arc=_global_narrative_arc(synthesis),
    )


def build_report_outline_row(*, synthesis: NatalSynthesisV2, source_version: str = "v2.0") -> models.ReportOutline:
    """Build an ORM row containing the deterministic outline payload."""

    outline = build_report_outline_v2(synthesis=synthesis, source_version=source_version)
    return models.ReportOutline(
        chart_id=synthesis.chart_id,
        status="ready",
        outline=outline.to_payload(),
        section_keys=outline.section_keys,
        source_version=source_version,
    )


def render_debug_outline_payload(*, outline: ReportOutlineV2, synthesis: NatalSynthesisV2) -> dict[str, Any]:
    """Render deterministic outline inspection data without text generation fields."""

    themes_by_id = {theme.id: theme for theme in synthesis.dominant_themes}
    return {
        "contract_version": DEBUG_OUTLINE_CONTRACT_VERSION,
        "chart_id": str(outline.chart_id),
        "source_version": outline.source_version,
        "sections": [
            {
                "id": section.id,
                "title": section.title,
                "owned_themes": [_debug_theme_payload(themes_by_id[theme_id]) for theme_id in section.owned_theme_ids],
                "reference_theme_ids": list(section.reference_theme_ids),
                "forbidden_theme_ids": list(section.forbidden_theme_ids),
                "evidence_ids": list(section.evidence_ids),
                "reference_evidence_ids": list(section.reference_evidence_ids),
                "grounding_status": section.grounding_status,
                "owned_evidence_count": len(section.evidence_ids),
                "reference_evidence_count": len(section.reference_evidence_ids),
            }
            for section in outline.sections
        ],
    }


def _themes_by_section(themes: tuple[SynthesisThemeV2, ...]) -> dict[str, tuple[SynthesisThemeV2, ...]]:
    grouped: dict[str, list[SynthesisThemeV2]] = {section_id: [] for section_id in SECTION_ORDER}
    for theme in themes:
        grouped.setdefault(theme.primary_section, []).append(theme)
    return {
        section_id: tuple(sorted(section_themes, key=_theme_rank_key)) for section_id, section_themes in grouped.items()
    }


def _reference_theme_ids(section_id: str, themes_by_section: dict[str, tuple[SynthesisThemeV2, ...]]) -> list[str]:
    references: list[str] = []
    for neighbor_section_id in _REFERENCE_NEIGHBORS[section_id]:
        neighbor_themes = themes_by_section.get(neighbor_section_id, ())
        if neighbor_themes:
            references.append(neighbor_themes[0].id)
    return sorted(references)


def _grounding_status(*, owned_evidence_ids: list[str], reference_evidence_ids: list[str]) -> str:
    if owned_evidence_ids:
        return "ready"
    if reference_evidence_ids:
        return "bridged"
    return "skipped"


def _global_narrative_arc(synthesis: NatalSynthesisV2) -> str:
    if not synthesis.dominant_themes:
        return "No deterministic themes available."
    top_titles = ", ".join(theme.title for theme in tuple(sorted(synthesis.dominant_themes, key=_theme_rank_key))[:3])
    return f"Deterministic arc from strongest natal themes: {top_titles}."


def _debug_theme_payload(theme: SynthesisThemeV2) -> dict[str, Any]:
    return {
        "id": theme.id,
        "title": theme.title,
        "summary": theme.summary,
        "fact_keys": list(theme.fact_keys),
        "evidence_ids": list(theme.evidence_ids),
        "weight": theme.weight,
        "confidence": theme.confidence,
    }


def _theme_rank_key(theme: SynthesisThemeV2) -> tuple[float, str]:
    return (-theme.weight, theme.id)


# V3 has a separate, immutable editorial registry. Never derive it from SECTION_ORDER.
@dataclass(frozen=True, slots=True)
class SelfTopic:
    key: str
    title: str
    question: str


SELF_V3 = (
    SelfTopic("core", "Ядро вашей личности", "Какая внутренняя потребность связывает внешне разные поступки?"),
    SelfTopic(
        "impression",
        "Каким вас видят и какой вы внутри",
        "Какое впечатление вы можете произвести и чего в нём не видно?",
    ),
    SelfTopic(
        "perception",
        "Как вы воспринимаете мир и мыслите",
        "На что вы обращаете внимание и как проверяете первое впечатление?",  # noqa: RUF001 — CHAPTERS.md
    ),
    SelfTopic(
        "emotions",
        "Ваши эмоции и переживания",
        "Как вы замечаете чувство, выражаете его и возвращаетесь в равновесие?",  # noqa: RUF001 — CHAPTERS.md
    ),
    SelfTopic(
        "desires",
        "Чего вы на самом деле хотите",
        "Ради чего результат стоит усилий, даже если его никто не заметит?",  # noqa: RUF001 — CHAPTERS.md
    ),
    SelfTopic(
        "action",
        "Как вы принимаете решения и действуете",
        "Что переводит намерение в поступок и как вы меняете способ действия при сопротивлении?",
    ),
    SelfTopic(
        "closeness",
        "Близость, доверие и уязвимость",
        "Как меняется ваше поведение, когда другой человек становится важен?",
    ),
    SelfTopic(
        "conflict",
        "Ваши внутренние противоречия",
        "Какие два важных для вас стремления трудно удовлетворить одновременно?",
    ),
    SelfTopic(
        "blindspots",
        "Что вы можете не замечать в себе",  # noqa: RUF001 — CHAPTERS.md
        "Где привычный способ помочь или справиться может дать неожиданный эффект?",
    ),
    SelfTopic(
        "potential",
        "Ваши сильные стороны и нереализованный потенциал",
        "Что у вас уже получается и где эта способность могла бы пригодиться ещё?",  # noqa: RUF001 — CHAPTERS.md
    ),
)


def validate_self_catalog(rows: tuple[tuple[str, str], ...]) -> None:
    if rows != tuple((topic.key, topic.title) for topic in SELF_V3):
        raise ValueError("invalid_self_catalog")


@dataclass(frozen=True, slots=True)
class OutlineStart:
    calculation: Admission
    reason: str | None


def accepts_self_core(claims: dict[str, object]) -> bool:
    return self_v3_group(claims, tuple(claims)).independent >= 2


def start_self_outline(calculation: Admission, enqueue: Callable[[dict[str, object]], None]) -> OutlineStart:
    """Retain the private calculation; hand off only admitted properties to synthesis."""
    if not accepts_self_core(calculation.claims):
        return OutlineStart(calculation, "birth_time_insufficient_core")
    enqueue(calculation.claims.copy())
    return OutlineStart(calculation, None)


_SELF_OWNERS = {
    "pattern": "core",
    "contact": "impression",
    "cue": "perception",
    "feeling": "emotions",
    "value": "desires",
    "step": "action",
    "trust": "closeness",
    "tension": "conflict",
    "side_effect": "blindspots",
    "application": "potential",
}


@dataclass(frozen=True, slots=True)
class SelfIdea:
    """One synthesis conclusion (canonical identity, not its wording) and required evidence."""

    conclusion: str
    role: str
    support: tuple[str, ...]
    counter: tuple[str, ...] = ()


def self_role_for_chapter(key: str) -> str:
    for role, owner in _SELF_OWNERS.items():
        if owner == key:
            return role
    raise ValueError("unknown_self_chapter")


def assign_self_ideas(ideas: tuple[SelfIdea, ...]) -> dict[str, tuple[SelfIdea, ...]]:
    owned: dict[str, list[SelfIdea]] = {}
    seen: set[str] = set()
    for idea in ideas:
        identity = " ".join(idea.conclusion.casefold().split())
        if not identity or identity in seen or idea.role not in _SELF_OWNERS:
            raise ValueError("invalid_self_ownership")
        seen.add(identity)
        owned.setdefault(_SELF_OWNERS[idea.role], []).append(idea)
    return {key: tuple(rows) for key, rows in owned.items()}


@dataclass(frozen=True, slots=True)
class PlannedChapter:
    topic: SelfTopic
    ideas: tuple[SelfIdea, ...]
    excluded: tuple[tuple[str, str], ...]

    @property
    def reason(self) -> str | None:
        return None if self.ideas else "insufficient_material"


@dataclass(frozen=True, slots=True)
class SelfOutline:
    chapters: tuple[PlannedChapter, ...]
    version: Literal["self_v3"] = "self_v3"

    @property
    def keys(self) -> tuple[str, ...]:
        return tuple(row.topic.key for row in self.chapters)

    def progress(self, statuses: dict[str, str]) -> tuple[int, int]:
        if not self.complete or statuses.keys() - set(self.keys):
            raise ValueError("invalid_self_progress")
        return sum(statuses.get(key) == "ready" for key in self.keys), len(self.keys)

    def freeze(self) -> bytes:
        if not self.complete:
            raise ValueError("incomplete_self_outline")
        return _SELF_CODEC.dump_json(self)

    def __post_init__(self) -> None:
        owned = assign_self_ideas(tuple(idea for row in self.chapters for idea in row.ideas))
        for row in self.chapters:
            if row.ideas != owned.get(row.topic.key, ()):
                raise ValueError("invalid_self_ownership")
            for idea in row.ideas:
                sources = {ref.rpartition(".")[0] for ref in idea.support}
                if len(sources) < (2 if row.topic.key == "core" else 1) or set(idea.support).intersection(idea.counter):
                    raise ValueError("invalid_self_evidence")
        if self.version != "self_v3" or tuple(row.topic for row in self.chapters) != SELF_V3:
            raise ValueError("invalid_self_catalog")

    @property
    def missing(self) -> tuple[str, ...]:
        return tuple(row.topic.key for row in self.chapters if row.reason)

    @property
    def complete(self) -> bool:
        return not self.missing


def plan_self(claims: dict[str, object], ideas: tuple[SelfIdea, ...]) -> SelfOutline:
    """Check every proposed angle against the same admission. Never weaken a premise."""
    owned = assign_self_ideas(ideas)
    rows = []
    for topic in SELF_V3:
        accepted = []
        excluded: set[tuple[str, str]] = set()
        for idea in owned.get(topic.key, ()):
            group = self_v3_group(claims, idea.support, counter=idea.counter)
            excluded.update(group.excluded)
            excluded.update((key, "derived") for key in group.derived)
            required = self_v3_group(claims, idea.support)
            if required.excluded or required.derived:
                continue
            if group.independent < (2 if topic.key == "core" else 1):
                excluded.add((idea.conclusion, "insufficient_independent_sources"))
                continue
            accepted.append(SelfIdea(idea.conclusion, idea.role, group.support, group.counter))
        rows.append(PlannedChapter(topic, tuple(accepted), tuple(sorted(excluded))))
    return SelfOutline(tuple(rows))


_SELF_CODEC = TypeAdapter(SelfOutline)


def restore_self_outline(blob: bytes) -> SelfOutline:
    plan = _SELF_CODEC.validate_json(blob, strict=True)
    if json.loads(plan.freeze()) != json.loads(blob):
        raise ValueError("unexpected_self_fields")
    return plan
