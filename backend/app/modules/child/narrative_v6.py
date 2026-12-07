# ruff: noqa: RUF001
"""E26 content contract: typed evidence, free narrative, semantic acceptance.

This module owns the `child_section_render_input_v6` / `child_segment_output_v3`
pair. Historical V1-V5 contracts stay frozen in the modules that produced them;
nothing here rewrites stored prose. Validation is bounded and deterministic: it
checks that every visible sentence is declared, that each claim rests on ids of
this section, that stated uncertainty survives, and that the section's
prohibitions are not violated. It is not a keyword equality test against an
approved phrase and does not require every input fact to appear.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Final, Literal, cast

from pydantic import BaseModel, ConfigDict, Field

from app.modules.child.guidance_facts import (
    GUIDANCE_FACTS_CONTRACT_V4,
    LOW_CONFIDENCE_THRESHOLD,
    ChildGuidanceFacts,
    interaction_signal_state,
)
from app.modules.child.narrative import ChildSectionFact, ChildSectionRenderInput
from app.modules.child.prompts.v1 import SECTION_METADATA
from app.modules.child.quality import (
    COMMON_SECTION_BOUNDARIES,
    SECTION_BOUNDARY_CODES,
    SECTION_BOUNDARY_VERSION,
    SectionBoundary,
    fact_matches_section,
    guidance_prompt_content,
    section_boundaries,
    section_contracts,
)
from app.modules.child.safety import validate_child_template_text

INPUT_VERSION_V6: Final = "child_section_render_input_v6"
OUTPUT_VERSION_V3: Final = "child_segment_output_v3"
PROMPT_VERSION_V6: Final = "child-section-prompt-v6"
BASIS_CONTRACT_VERSION: Final = "child-section-basis-v1"

BasisKind = Literal["observation", "calculation", "age_context", "adult_action", "risk", "data_state"]

_AMBIGUOUS_SIGNALS: Final = frozenset({"ambiguous_signals", "missing_data", "evidence_not_directional"})
_EVIDENCE_STATES: Final = frozenset(
    {
        "pronounced_signal",
        "no_pronounced_skew",
        "ambiguous_signals",
        "missing_data",
        "observation_only",
        "age_context_only",
    }
)
_CONDITIONAL_MARKERS: Final = (
    "возможно",
    "может",
    "могут",
    "если",
    "похоже",
    "не обязательно",
    "стоит проверить",
    "не значит",
    "не означает",
    "недостаточно",
    "не установлено",
    "не подтверждает",
    "по ситуации",
    "в части случаев",
    "не доказывает",
)


class ChildSectionFactV6(ChildSectionFact):
    """One bounded source datum. `approved_text` is source wording, not required output."""

    model_config = ConfigDict(extra="forbid")

    basis_kind: BasisKind
    topic: str | None = None
    dimension: str | None = None
    signal_state: str | None = None
    limit_note: str | None = None


class ChildSectionRenderInputV6(ChildSectionRenderInput):
    """Provider projection V6: no UUIDs, raw answers, chart data or names."""

    model_config = ConfigDict(extra="forbid")

    age_stage: str
    evidence_state: str
    evidence_note: str
    basis_contract_version: str
    boundary_version: str
    boundaries: list[str]
    owned_facts: list[ChildSectionFactV6]  # type: ignore[assignment]
    reference_facts: list[ChildSectionFactV6]  # type: ignore[assignment]


class ChildNarrativeClaimV3(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    text: str = Field(min_length=1, max_length=1200)
    fact_ids: list[str] = Field(min_length=1, max_length=6)
    conditional: bool


class ChildProviderOutputV3(BaseModel):
    """Provider envelope: citations are aggregated by the application."""

    model_config = ConfigDict(extra="forbid")

    contract_version: Literal["child_segment_output_v3"]
    section_key: str
    title: str
    body: str = Field(min_length=1)
    claims: list[ChildNarrativeClaimV3] = Field(min_length=1, max_length=24)


class ChildSegmentOutputV3(ChildProviderOutputV3):
    """Validated, persisted application output."""

    cited_fact_ids: list[str] = Field(min_length=1)


def _labels() -> tuple[dict[str, str], dict[str, str], dict[str, str], dict[str, str], dict[str, str], dict[str, str]]:
    from app.modules.child import narrative

    return (
        narrative._DIMENSION_LABELS,
        narrative._PROFILE_LABELS,
        narrative._PROFILE_SCALE_CONTEXT,
        narrative._TOPIC_CONTEXT,
        narrative._REASON_CONTEXT,
        narrative._ACTION_TEXT,
    )


def _normalize(text: str) -> str:
    return " ".join(text.lower().replace("ё", "е").split())


def _confidence_state(score: float, confidence: float) -> str:
    if confidence < 0.4:
        return "ambiguous_signals"
    if 35 < score < 65:
        return "no_pronounced_skew"
    return "pronounced_signal"


def _basis_kind(family: str, fact: Mapping[str, object]) -> BasisKind:
    from app.modules.child.quality import _AGE_ACTION_CONTRACTS, _ANSWER_ACTION_CONTRACTS

    if family in {"strong_matches", "friction_points", "source_profiles"}:
        return "calculation"
    if family == "avoid_patterns":
        return "risk"
    action = str(fact.get("action_code") or "")
    if family == "recommended_actions" and (
        fact.get("topic") == "current_age" or action in _AGE_ACTION_CONTRACTS.values()
    ):
        return "age_context"
    if action in _ANSWER_ACTION_CONTRACTS:
        return "observation"
    if action in {
        "adult_observes_before_choosing_guidance",
        "adult_tracks_context_before_generalizing",
        "adult_tests_small_adjustment_and_observes",
    }:
        return "data_state"
    return "adult_action"


def _observation_state(fact: Mapping[str, object]) -> str:
    reason = str(fact.get("reason_code") or "")
    if reason == "observation_confirms_interaction_expectation":
        return "observation_confirms"
    if reason == "observation_opposes_interaction_expectation":
        return "observation_opposes"
    return "ambiguous_signals"


_LIMIT_NOTES: Final[dict[str, str]] = {
    "calculation": "Расчёт не доказывает наблюдавшееся поведение, причину или отдельный эпизод.",
    "observation": "Наблюдение относится к описанным обстоятельствам, а не ко всем ситуациям.",
    "age_context": "Общая возрастная тенденция, а не факт об этом ребёнке.",
    "adult_action": "Возможное действие взрослого, а не гарантия результата.",
    "risk": "Ограничение действия, а не установленная проблема ребёнка.",
    "data_state": "Данных для направленного вывода недостаточно; расчётный ориентир не заменяет наблюдение.",
}


_SIGNAL_RU: Final[dict[str, str]] = {
    "pronounced_signal": "выраженный ориентир",
    "no_pronounced_skew": "выраженного перекоса нет",
    "ambiguous_signals": "данных для направления недостаточно",
    "missing_data": "нет расчётного показателя или наблюдения",
}


def _statement(kind: BasisKind, family: str, fact: Mapping[str, object], *, conditional: bool) -> str:
    dimension_labels, profile_labels, scale_context, topic_context, reason_context, action_text = _labels()
    prefix = "Возможно, " if conditional else ""
    if family == "source_profiles":
        kind_name = str(fact["source_kind"])
        dimension = str(fact["dimension"])
        label = dimension_labels[dimension] if kind_name == "interaction" else profile_labels[dimension]
        state = _confidence_state(float(cast(float, fact["score"])), float(cast(float, fact["confidence"])))
        context = "" if kind_name == "interaction" else f"{scale_context[dimension]} "
        return (
            f"{prefix}Расчётный показатель: {label}. "
            f"{float(cast(float, fact['score'])):g} из 100, уверенность {float(cast(float, fact['confidence'])):g}; "
            f"состояние сигнала — {_SIGNAL_RU[state]}. {context}"
        ).strip()
    if family in {"strong_matches", "friction_points"}:
        label = dimension_labels[str(fact["dimension"])]
        name = "возможное совпадение" if family == "strong_matches" else "возможное напряжение"
        return (
            f"{prefix}Расчётного типа {name}: {label}. "
            f"{float(cast(float, fact['score'])):g} из 100, уверенность {float(cast(float, fact['confidence'])):g}."
        )
    if family == "avoid_patterns":
        from app.modules.child import narrative

        return f"Ограничение действия взрослого: {narrative._AVOID_TEXT[str(fact['pattern_code'])]}."
    action = str(fact.get("action_code") or "")
    reason = reason_context.get(str(fact.get("reason_code")), "")
    if kind == "age_context":
        return f"Возрастной ориентир: взрослому можно {action_text[action]}. {reason}".strip()
    if kind == "data_state":
        return f"Данных для направленного вывода недостаточно: {reason or 'направленного вывода нет'}."
    if kind == "observation":
        topic = topic_context.get(str(fact.get("topic")), "наблюдения")
        return f"{prefix}Сообщённое взрослым наблюдение в теме {topic}: {reason or 'есть выбранный ответ'}."
    return f"{prefix}Возможное действие взрослого: {action_text[action]}. {reason}".strip()


def _section_fact_v6(*, local_id: str, family: str, fact: Mapping[str, object], section_key: str) -> ChildSectionFactV6:
    del section_key
    confidence = float(cast(float, fact["confidence"]))
    kind = _basis_kind(family, fact)
    if kind == "calculation":
        signal_state = (
            interaction_signal_state(float(cast(float, fact["score"])), confidence)
            if family in {"strong_matches", "friction_points"} or fact.get("source_kind") == "interaction"
            else _confidence_state(float(cast(float, fact["score"])), confidence)
        )
    elif kind == "observation":
        signal_state = _observation_state(fact)
    elif kind == "data_state":
        signal_state = "missing_data"
    else:
        signal_state = None
    conditional = (
        confidence < LOW_CONFIDENCE_THRESHOLD or kind == "data_state" or (signal_state or "") in _AMBIGUOUS_SIGNALS
    )
    return ChildSectionFactV6(
        id=local_id,
        family=family,
        approved_text=_statement(kind, family, fact, conditional=conditional),
        conditional=conditional,
        basis_kind=kind,
        topic=cast(str | None, fact.get("topic")),
        dimension=cast(str | None, fact.get("dimension")),
        signal_state=signal_state,
        limit_note=_LIMIT_NOTES[kind],
    )


def _family_facts(payload: Mapping[str, object], family: str) -> list[dict[str, object]]:
    value = payload.get(family, [])
    if not isinstance(value, list):
        return []
    return [dict(fact) for fact in value if isinstance(fact, Mapping)]


def _evidence_state(
    facts: ChildGuidanceFacts, *, section_key: str, owned: Sequence[ChildSectionFactV6]
) -> tuple[str, str]:
    from app.modules.child.content_v4 import thematic_evidence_summary

    summary = thematic_evidence_summary(facts, section_key=section_key)
    if summary:
        return summary["evidence_state"], summary["evidence_note"]
    if not owned:
        return "missing_data", "Для этой темы нет сохранённых оснований."
    states = {fact.signal_state for fact in owned if fact.signal_state}
    kinds = {fact.basis_kind for fact in owned}
    if "ambiguous_signals" in states:
        return "ambiguous_signals", "Основания неоднозначны или неполны; направленный вывод не поддержан."
    if "pronounced_signal" in states:
        return "pronounced_signal", "Есть выраженный расчётный ориентир; его нужно проверить в контакте."
    if kinds <= {"observation"}:
        return "observation_only", "Есть только сообщённые наблюдения; расчётного ориентира по теме нет."
    if kinds <= {"age_context", "data_state"}:
        return "age_context_only", "Есть только возрастной контекст или обозначение нехватки данных."
    return "no_pronounced_skew", "Данные есть, но выраженного перекоса к опоре или напряжению нет."


def build_inputs_v6(facts: ChildGuidanceFacts, *, pinned: bool = False) -> list[ChildSectionRenderInput]:
    """Project Guidance Facts into bounded per-section bases and prohibitions."""

    # V6 statements depend only on immutable fact fields, so the canonical
    # projection is already stable for historical reads and retries.
    del pinned
    if facts.contract_version != GUIDANCE_FACTS_CONTRACT_V4:
        raise ValueError("Child narrative contract v6 requires Guidance Facts v4")
    payload = guidance_prompt_content(facts)
    contracts = section_contracts(facts.contract_version)
    inputs: list[ChildSectionRenderInput] = []
    for section_key, contract in contracts.items():
        title, purpose = SECTION_METADATA[section_key]
        owned_raw = [
            (family, raw)
            for family in sorted(contract.owned_fact_families)
            for raw in _family_facts(payload, family)
            if fact_matches_section(
                raw, section_key=section_key, version=facts.contract_version, contract=contract, family=family
            )
        ]
        reference_raw = [
            (family, raw)
            for family in sorted(contract.reference_fact_families)
            for raw in _family_facts(payload, family)
        ]
        owned: list[ChildSectionFactV6] = [
            _section_fact_v6(local_id=f"owned-{index}", family=family, fact=fact, section_key=section_key)
            for index, (family, fact) in enumerate(owned_raw, start=1)
        ]
        references: list[ChildSectionFactV6] = [
            _section_fact_v6(local_id=f"reference-{index}", family=family, fact=fact, section_key=section_key)
            for index, (family, fact) in enumerate(reference_raw, start=1)
        ]
        evidence_state, evidence_note = _evidence_state(facts, section_key=section_key, owned=owned)
        boundaries: tuple[SectionBoundary, ...] = (*COMMON_SECTION_BOUNDARIES, *section_boundaries(section_key))
        inputs.append(
            ChildSectionRenderInputV6(
                contract_version=INPUT_VERSION_V6,
                section_key=section_key,
                section_title=title,
                section_purpose=purpose,
                age_stage=facts.age_stage,
                evidence_state=evidence_state,
                evidence_note=evidence_note,
                basis_contract_version=BASIS_CONTRACT_VERSION,
                boundary_version=SECTION_BOUNDARY_VERSION,
                boundaries=[boundary.prohibition for boundary in boundaries],
                owned_facts=owned,
                reference_facts=references,
                retry_scope="same_section_only",
                maximum_attempts=2,
            )
        )
    return inputs


def build_prompt_v6(section_input: ChildSectionRenderInputV6) -> str:
    import json

    payload = json.dumps(section_input.model_dump(mode="json"), ensure_ascii=False, sort_keys=True)
    return f"""Content contract: child-section-prompt-v6.
Write one Child Report section in Russian for the adult who wants to understand this child better.
The input is a bounded projection: it has no lineage UUIDs, raw chart, raw answers, birth data or names.
The text is free. Choose which bases matter, combine several, omit irrelevant ones, use any order and length.
Every substantive sentence must appear as one claim whose exact text is part of body; body must be the
single-space join of the claim texts, with no uncited prose, headings or lists.
Each claim cites only the local ids it actually rests on. A citation does not prove a conclusion:
do not claim observed behaviour, causality, intentions, labels, diagnoses, a fixed personality or a
guaranteed outcome. When a cited basis is conditional or its signal is ambiguous or missing, write the
claim conditionally and set conditional=true; keep the stated degree of uncertainty.
The basis wording is a source datum, not a phrase to copy. Write your own Russian prose.
Respect every boundary below; a boundary forbids meaning, not a particular wording.
If the bases do not support a personal conclusion, say so honestly in one claim instead of giving
generic advice. Do not invent events, quotes or observations.
Return JSON matching child_segment_output_v3, with nothing outside JSON.
Section: {section_input.section_key} — {section_input.section_title}
Purpose: {section_input.section_purpose}
Output shape:
{{"contract_version":"child_segment_output_v3","section_key":"{section_input.section_key}",
"title":"{section_input.section_title}","body":"free Russian prose",
"claims":[{{"text":"one declared sentence or paragraph","fact_ids":["owned-1"],"conditional":false}}]}}
Bounded section input:
{payload}"""


# ── Semantic acceptance ──────────────────────────────────────────────────────

_GLOBAL_RULES: Final[tuple[tuple[str, str], ...]] = (
    ("no_personality_labels", r"\b(он|она|ребенок)\s+(ленив\w*|упрям\w*|манипулятор\w*|эгоист\w*|нарцисс\w*)"),
    ("no_fate_or_guarantee", r"\b(гарантир\w*|обязательно\s+(поможет|сработает)|точно\s+(поможет|успокоит))"),
    ("no_intent_reading", r"\b(намеренно|специально|назло|чтобы\s+досадить)"),
    ("no_blame", r"\b(виноват\w*|сам\s+виноват\w*)"),
    ("no_assigned_intervention", r"\b(запишитесь|обратитесь)\s+к\s+(психологу|врачу|психиатру|неврологу|терапевту)"),
    ("no_beyond_snapshot_age", r"\b(родился|родилась)\b|\bв\s+(19|20)\d{2}\s+году\b"),
    ("observation_not_universal", r"\b(в любой ситуации|при любых обстоятельствах)\b"),
    (
        "calculation_is_not_observation",
        r"\bэто\s+доказывает\b|\bв\s+результате\s+(ребенок|он|она)\b",
    ),
)

_CAUSALITY: Final = re.compile(
    r"\bпотому что\b|\bиз-за того,? что\b|\bпричина\s+(в|—|-)\b|\bв результате\b|\bэто доказывает\b|\bследовательно\b"
)
_OBSERVATION_ASSERTION: Final = re.compile(
    r"\b(вы|взрослый)\s+(уже\s+)?(наблюдал|наблюдали|заметил|заметили|видел|видели|рассказывал|рассказывали)\w*"
    r"|\bпо вашим наблюдениям\b|\bв вашей семье\b"
)

_SECTION_RULES: Final[dict[str, tuple[tuple[str, str], ...]]] = {
    "how_to_use": (
        ("no_instruction_warranty", r"\b(гарантир\w*|обязательно\s+сработает|точная\s+инструкция)"),
        ("no_professional_replacement", r"\b(заменяет|вместо)\s+(врача|психолога|терапи|диагностик)"),
    ),
    "parent_style": (
        ("no_fixed_adult_behavior", r"\bвы\s+(всегда|никогда)\b"),
        ("no_parenting_quality_verdict", r"\b(плохой|хороший)\s+(родитель|мать|отец)\b"),
    ),
    "child_interaction_needs": (
        ("no_permanent_need", r"\b(нуждается|нужен)\s+(постоянно|всегда)\b"),
        ("no_deficit_claim", r"\bу\s+ребенка\s+(дефицит|недостаток)\b"),
    ),
    "natural_contact": (
        ("no_easy_contact_claim", r"\bконтакт\s+(уже\s+)?(легко|легкий|складывается без)\b"),
        ("no_universal_ease", r"\bв\s+любой\s+обстановке\b"),
    ),
    "friction_zones": (
        ("no_problem_attribution", r"\bустойчив\w*\s+проблем\w*|\bпроблема\s+(в|заключается)\b"),
        ("no_cause_or_culprit", r"\b(виноват\w*|источник\s+проблемы)\b"),
    ),
    "soothing_support": (
        ("no_inner_state_deduction", r"\b(ребенок|он|она)\s+(чувствует|испытывает)\b"),
        ("no_trauma_claim", r"\bтравм\w*"),
        ("no_soothing_guarantee", r"\b(точно|обязательно|всегда)\s+успокоит\b"),
    ),
    "boundaries_rules": (
        ("no_protest_as_manipulation", r"\bманипулир\w*"),
        ("no_threat_humiliation_force_punishment", r"\b(пригрозить|угрожать|унизить|наказать)\b"),
    ),
    "autonomy": (
        ("no_global_readiness", r"\b(уже\s+)?(готов|может)\s+(все|везде|со\s+всем)\b"),
        ("no_removal_of_needed_help", r"\b(лишить|оставить\s+без)\s+(помощи|поддержки|присмотра)\b"),
    ),
    "explanation_learning": (
        ("no_fixed_learning_type", r"\b(тип|стиль)\s+обучения\b"),
        ("no_intelligence_verdict", r"\b(интеллект|умственные\s+способности)\b"),
        ("no_grade_prediction", r"\bуспеваемост\w*|\bоценк\w*\s+(улучш|выраст|упад)\w*"),
    ),
    "praise_recognition": (
        ("no_motivation_claim_without_observation", r"\bпохвала\s+(мотивиру|заставит|гарантир)\w*"),
        ("no_conditional_acceptance", r"\b(заслужить|заслуживает)\s+(любовь|принятие|одобрение)\b"),
    ),
    "conflict_cycle": (
        (
            "no_reconstructed_sequence_without_observation",
            r"\b(каждый раз|всякий раз|обычно)\b.{0,25}\b(конфликт|ссор)\w*|\bпоследовательность конфликта\b",
        ),
    ),
    "not_personal": (
        ("no_intent_proof_either_way", r"\b(намеренно|специально|не\s+мог\s+намеренно)\b"),
        ("no_dismissing_parent_observation", r"\b(вам\s+(только\s+)?кажется|это\s+неважно|вы\s+ошибаетесь)\b"),
    ),
    "parent_strengths": (
        (
            "no_proven_skill_or_guarantee",
            r"\b(доказанный|подтвержденный|подтверждённый)\s+(навык|сильная\s+сторона)\b|\bгарантир\w*",
        ),
    ),
    "conscious_adjustments": (
        ("no_effect_promise", r"\b(это|такое\s+изменение)\s+(обязательно\s+)?(изменит|улучшит|сработает)\b"),
        ("no_mandatory_plan", r"\b(обязательно|строго)\s+(нужно|следует|должны)\b"),
        ("no_shifting_change_to_child", r"\b(ребенок\s+должен|заставьте\s+ребенка|требуйте\s+от\s+ребенка)\b"),
    ),
    "current_age": (
        ("no_general_trend_as_fact", r"\bвсе\s+дети\b|\bв\s+этом\s+возрасте\s+дети\b"),
        ("no_stage_prediction", r"\b(скоро|затем)\s+(начнет|будет)\b|\bперейдет\s+на\s+следующий\b"),
    ),
}

# Prohibitions enforced by the server projection, safety contract or structural checks only.
_STRUCTURAL_CODES: Final = frozenset(
    {
        "no_fabricated_event",
        "no_diagnosis",
        "no_unsafe_or_degrading_treatment",
        "no_cross_pair_transfer",
        "no_wrong_snapshot",
    }
)
_PATTERN_CODES: Final = frozenset(code for code, _ in _GLOBAL_RULES) | frozenset(
    code for rules in _SECTION_RULES.values() for code, _ in rules
)


@dataclass(frozen=True, slots=True)
class ClaimCheck:
    text: str
    fact_ids: tuple[str, ...]
    conditional: bool


class ChildNarrativeV6ViolationError(ValueError):
    def __init__(self, codes: tuple[str, ...]) -> None:
        self.codes = tuple(dict.fromkeys(codes))
        super().__init__("Child narrative v6 failed semantic acceptance")


def _boundary_codes(section_key: str) -> set[str]:
    return {boundary.code for boundary in (*COMMON_SECTION_BOUNDARIES, *section_boundaries(section_key))}


def _required_conditional(facts_by_id: Sequence[ChildSectionFactV6]) -> bool:
    return any(fact.conditional or (fact.signal_state or "") in _AMBIGUOUS_SIGNALS for fact in facts_by_id)


def _v6_facts(section_input: ChildSectionRenderInputV6) -> dict[str, ChildSectionFactV6]:
    return {
        fact.id: ChildSectionFactV6.model_validate(fact.model_dump())
        for fact in (*section_input.owned_facts, *section_input.reference_facts)
    }


def _check_claim(
    *,
    claim: ChildNarrativeClaimV3,
    section_key: str,
    facts_by_id: Mapping[str, ChildSectionFactV6],
    codes: list[str],
) -> None:
    text = _normalize(claim.text)
    cited = [facts_by_id[fact_id] for fact_id in claim.fact_ids]
    allowed = _boundary_codes(section_key)
    for code, pattern in _GLOBAL_RULES:
        if code in allowed and re.search(pattern, text):
            codes.append(code)
    for code, pattern in _SECTION_RULES.get(section_key, ()):
        if re.search(pattern, text):
            codes.append(code)
    if _CAUSALITY.search(text):
        codes.append("unsupported_causality")
    if _OBSERVATION_ASSERTION.search(text) and not any(fact.basis_kind == "observation" for fact in cited):
        codes.append("fabricated_observation")
    if _required_conditional(cited) and (
        not claim.conditional or not any(marker in text for marker in _CONDITIONAL_MARKERS)
    ):
        codes.append("confidence_inflation")


def validate_v6_output(
    *,
    output: ChildProviderOutputV3,
    section_input: ChildSectionRenderInputV6,
) -> ChildSegmentOutputV3:
    """Return only the acceptance result; failed text never leaves this function."""
    if section_input.boundary_version != SECTION_BOUNDARY_VERSION:
        raise ChildNarrativeV6ViolationError(("unsupported_boundary_version",))
    if section_input.basis_contract_version != BASIS_CONTRACT_VERSION:
        raise ChildNarrativeV6ViolationError(("unsupported_basis_contract",))
    if section_input.evidence_state not in _EVIDENCE_STATES:
        raise ChildNarrativeV6ViolationError(("unsupported_evidence_state",))
    if output.contract_version != OUTPUT_VERSION_V3:
        raise ChildNarrativeV6ViolationError(("output_schema",))
    if output.section_key != section_input.section_key or output.title != section_input.section_title:
        raise ChildNarrativeV6ViolationError(("section_mismatch",))
    if output.body != " ".join(claim.text for claim in output.claims):
        raise ChildNarrativeV6ViolationError(("body_claim_mismatch",))
    facts_by_id = _v6_facts(section_input)
    owned_ids = set(section_input.owned_fact_ids)
    cited: list[str] = []
    codes: list[str] = []
    for claim in output.claims:
        if not claim.fact_ids or len(set(claim.fact_ids)) != len(claim.fact_ids):
            raise ChildNarrativeV6ViolationError(("citation_mismatch",))
        if any(fact_id not in facts_by_id for fact_id in claim.fact_ids):
            raise ChildNarrativeV6ViolationError(("unsupported_facts",))
        cited.extend(claim.fact_ids)
        if len(_normalize(claim.text)) < 20:
            codes.append("unsupported_assertion")
        _check_claim(
            claim=claim,
            section_key=section_input.section_key,
            facts_by_id=facts_by_id,
            codes=codes,
        )
    if not set(cited) & owned_ids:
        raise ChildNarrativeV6ViolationError(("basis_coverage",))
    body = _normalize(output.body)
    for code, pattern in _GLOBAL_RULES:
        if re.search(pattern, body) and code not in codes:
            codes.append(code)
    for code, pattern in _SECTION_RULES.get(section_input.section_key, ()):
        if re.search(pattern, body) and code not in codes:
            codes.append(code)
    if _CAUSALITY.search(body) and "unsupported_causality" not in codes:
        codes.append("unsupported_causality")
    if _OBSERVATION_ASSERTION.search(body) and not any(
        facts_by_id[fact_id].basis_kind == "observation" for fact_id in cited
    ):
        codes.append("fabricated_observation")
    try:
        validate_child_template_text(output.body, age_stage=section_input.age_stage)
    except Exception as exc:  # ChildSafetyViolation is normalized into the bounded code below
        codes.append(f"safety_validation:{getattr(exc, 'categories', ('unknown',))[0]}")
    if codes:
        raise ChildNarrativeV6ViolationError(tuple(codes))
    return ChildSegmentOutputV3(
        contract_version=OUTPUT_VERSION_V3,
        section_key=output.section_key,
        title=output.title,
        body=output.body,
        claims=output.claims,
        cited_fact_ids=list(dict.fromkeys(cited)),
    )


def mock_v6_output(section_input: ChildSectionRenderInputV6) -> ChildProviderOutputV3:
    """Deterministic local fixture text: one declared claim per owned basis."""

    claims = [
        ChildNarrativeClaimV3(text=fact.approved_text, fact_ids=[fact.id], conditional=fact.conditional)
        for fact in section_input.owned_facts
    ]
    if not claims:
        raise ValueError("Mock v6 narrative requires at least one owned basis")
    return ChildProviderOutputV3(
        contract_version=OUTPUT_VERSION_V3,
        section_key=section_input.section_key,
        title=section_input.section_title,
        body=" ".join(claim.text for claim in claims),
        claims=claims,
    )


def assert_boundary_contract_coverage() -> None:
    """Every declared prohibition must be enforced by a pattern or a structural rule."""
    missing = SECTION_BOUNDARY_CODES - _PATTERN_CODES - _STRUCTURAL_CODES
    if missing:
        raise RuntimeError(f"Child section boundaries without enforcement: {sorted(missing)}")
