# ruff: noqa: RUF001
"""Validate Astrotype v2 LLM report segment outputs."""

from __future__ import annotations

import json
import re

from app.chart_engine.types import ZODIAC_SIGNS
from app.modules.astrotype_v2.schemas import ReportSegmentOutputV2, SectionRenderInputV2


class SegmentValidationError(ValueError):
    """Raised when one v2 segment response violates the section contract."""


def validate_segment_output_v2(
    *,
    output: ReportSegmentOutputV2,
    section_input: SectionRenderInputV2,
) -> ReportSegmentOutputV2:
    """Validate one typed segment output against its curated section input."""

    if output.section_id != section_input.section_id:
        raise SegmentValidationError("section_id mismatch")

    allowed_evidence_ids = set(section_input.evidence_ids) | {
        evidence_id for theme in section_input.reference_themes for evidence_id in theme.evidence_ids
    }
    output_evidence_ids = set(output.evidence_ids)
    if not output_evidence_ids:
        raise SegmentValidationError("missing evidence ids")
    unknown_evidence_ids = output_evidence_ids - allowed_evidence_ids
    if unknown_evidence_ids:
        raise SegmentValidationError(f"unknown evidence ids: {sorted(unknown_evidence_ids)}")

    missing_evidence_ids = set(section_input.evidence_ids) - output_evidence_ids
    if missing_evidence_ids:
        raise SegmentValidationError(f"missing owned evidence ids: {sorted(missing_evidence_ids)}")

    owned_theme_ids = {theme.id for theme in section_input.owned_themes}
    forbidden_theme_ids = set(section_input.forbidden_theme_ids)
    covered_theme_ids = set(output.covered_theme_ids)
    expanded_forbidden = covered_theme_ids & forbidden_theme_ids
    if expanded_forbidden:
        raise SegmentValidationError(f"forbidden theme expansion: {sorted(expanded_forbidden)}")

    missing_owned = owned_theme_ids - covered_theme_ids
    if missing_owned:
        raise SegmentValidationError(f"missing owned theme coverage: {sorted(missing_owned)}")

    if _contains_excluded_terms(output.body):
        raise SegmentValidationError("excluded typology leakage")

    if _contains_raw_fact_dump(output.body):
        raise SegmentValidationError("raw fact dump segment body")

    if _contains_generic_filler(output.body):
        raise SegmentValidationError("generic filler segment body")

    if not output.continuation_complete:
        if not output.continuation_cursor:
            raise SegmentValidationError("continuation cursor required")
        if _is_technically_empty(output.body):
            raise SegmentValidationError("underdeveloped segment body")
        return output

    _validate_product_depth(body=output.body, section_id=section_input.section_id)
    _validate_required_depth_moves(output.body)
    return output


def section_depth_floor(section_id: str) -> tuple[int, int]:
    """Return minimum complete-section word and paragraph counts."""

    if section_id == "core_pattern":
        return 450, 4
    return 300, 3


def _paragraphs(body: str) -> list[str]:
    return [paragraph.strip() for paragraph in re.split(r"\n\s*\n", body) if paragraph.strip()]


def _word_count(body: str) -> int:
    return len(re.findall(r"[\wЁёА-Яа-я-]+", body, flags=re.UNICODE))


def _is_technically_empty(body: str) -> bool:
    return len(_paragraphs(body)) < 3 or _word_count(body) < 80


def _validate_product_depth(*, body: str, section_id: str) -> None:
    min_words, min_paragraphs = section_depth_floor(section_id)
    paragraphs = _paragraphs(body)
    words = _word_count(body)
    if len(paragraphs) < min_paragraphs or words < min_words:
        raise SegmentValidationError(
            f"underdeveloped segment body: expected at least {min_words} words and {min_paragraphs} paragraphs"
        )


def _validate_required_depth_moves(body: str) -> None:
    lowered = body.lower()
    required_groups = {
        "mechanism": ("механизм", "внутренн", "психологическ"),
        "lived manifestation": (
            "проявля",
            "жизн",
            "повседнев",
            "на практике",
            "в поведени",
            "в отношени",
            "в конкретн",
            "реальн",
        ),
        "tension": ("напряж", "конфликт", "поляр", "противореч"),
        "protection shadow": ("защит", "тень", "под давлением", "компенсац"),
        "mature expression": ("зрел",),
    }
    missing = [label for label, markers in required_groups.items() if not any(marker in lowered for marker in markers)]
    if missing:
        raise SegmentValidationError(f"missing depth moves: {missing}")


def _contains_raw_fact_dump(body: str) -> bool:
    lowered = body.lower()
    technical_hits = sum(
        1
        for pattern in (
            r"\b(is in|with orb|orb of|house\s+\d+)\b",
            r"\b(sun|moon|mercury|venus|mars|jupiter|saturn)\s+(in|conjunct|square|opposition|trine|sextile)\b",
            r"\b\d+(?:\.\d+)?°\b",
            r"\baspect\b",
        )
        if re.search(pattern, lowered)
    )
    label_hits = len(re.findall(r"\b(?:sun|moon|mercury|venus|mars|jupiter|saturn|house|orb|aspect)\b", lowered))
    return technical_hits >= 2 or label_hits >= 10


def _contains_generic_filler(body: str) -> bool:
    lowered = body.lower()
    generic_phrases = (
        "уникальная энергия",
        "раскрыть свой потенциал",
        "вселенная помогает",
        "важно найти баланс",
        "следуйте своему сердцу",
        "this placement makes you",
        "you are a very special person",
    )
    return sum(1 for phrase in generic_phrases if phrase in lowered) >= 2


def _contains_excluded_terms(body: str) -> bool:
    lowered = body.lower()
    return any(fragment in lowered for fragment in ("socionics", "model a", "function strengths", "archetype"))


class SelfRefusalError(ValueError):
    """No provider payload in failure diagnostics. Retry eligibility is not authorization."""

    def __init__(self, stage: str, code: str, *, fact_key: str | None = None) -> None:
        self.fact_key = fact_key
        self.stage = stage
        self.code = code
        self.retryable = stage in {"transport", "json", "contract"}
        super().__init__(f"{stage}:{code}")


# V3 checks only explicit, unqualified statements. A lexical hit on its own is not a refusal.
_PLANETS = {
    "солнце": "Sun",
    "луна": "Moon",
    "меркурий": "Mercury",
    "венера": "Venus",
    "марс": "Mars",
    "юпитер": "Jupiter",
    "сатурн": "Saturn",
    "уран": "Uranus",
    "нептун": "Neptune",
    "плутон": "Pluto",
    "асцендент": "Ascendant",
}
_SIGNS = dict(
    zip(
        [
            "овне",
            "тельце",
            "близнецах",
            "раке",
            "льве",
            "деве",
            "весах",
            "скорпионе",
            "стрельце",
            "козероге",
            "водолее",
            "рыбах",
        ],
        ZODIAC_SIGNS,
        strict=True,
    )
)
_PLACEMENT = re.compile(
    rf"\b(?P<planet>{'|'.join(_PLANETS)})\s+(?:(?:находится|стоит|расположена?|—)\s+)?"
    rf"(?P<neg>не\s+)?в(?:о)?\s+(?:(?P<sign>{'|'.join(_SIGNS)})|(?P<house>1[0-2]|[1-9])(?:-м)?\s+доме)\b"
)
_ASPECTS = {
    "квадрат": "square",
    "квадратуру": "square",
    "тригон": "trine",
    "секстиль": "sextile",
    "оппозицию": "opposition",
    "соединение": "conjunction",
    "квинконс": "quincunx",
}
_PAIR = re.compile(
    rf"(?:в вашей карте )?({'|'.join(_PLANETS)}) и ({'|'.join(_PLANETS)}) (не )?образуют ({'|'.join(_ASPECTS)})[.!]?"
)
_DIRECT = re.compile(r"(?:(?:в вашей (?:натальной )?карте|у вас) )?(?:ваш(?:а|е)? )?")


_INTERNAL_REF = re.compile(
    r"\b(?:placement:|self_(?:chapter|synthesis|author_input|input)_v3\b|(?:profile|user|snapshot|edition)_id\b)"
    r"|[0-9a-fA-F]{16}_[0-9]+|\[f[0-9]+\]"
    r"|\b[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}\b"
)


# Only V3 assigns fN labels. Keep the label case-sensitive (e.g. F1 is a key).
_SELF_BODY_REF = re.compile(
    r"\b(?i:солнц[еау]|солнцем|(?:лун|венер)(?:[аыуе]|ой|ою)|меркури(?:[йяюе]|ем)"
    r"|(?:марс|юпитер|сатурн|уран|нептун|плутон)(?:[ауе]|ом)?)\s*\(\s*f[1-9][0-9]*\s*\)"
)


# V2 has no chapter-local rows. Match serialized fact keys, not planet names.
# Consume assigned values before matching bare markers from the shared policy.
_BODY_KEY = rf"(?:{'|'.join(_PLANETS.values())}|MC|North Node|Lilith|Chiron)"
# fact_extractor uses slugged fact keys but preserves raw body names in source keys.
_FACT_BODY = r"(?:North Node|[a-zA-Z_]+)"
_READER_REF = re.compile(
    r"\b(?:fact:)?(?:placement:[a-zA-Z0-9_-]+(?:[:.][a-zA-Z0-9_-]+)*"
    rf"|planet_position:{_FACT_BODY}\b|aspect:{_FACT_BODY}:{_FACT_BODY}:[a-zA-Z_]+\b"
    r"|balance:[a-z_]+:[a-z0-9_]+\b|pattern:[a-z0-9_]+\b)"
    r"|\b(?:profile|user|snapshot|edition)_id\s*[:=]\s*[a-zA-Z0-9_-]+"
    rf"|\b{_BODY_KEY}\.(?:sign|house|retrograde|sign_degree|longitude)\b"
    rf"|\b{_BODY_KEY}:{_BODY_KEY}\.(?:aspect|orb_degrees|applying)\b"
    r"|\b(?:element|modality|house)(?:\.population|:[a-zA-Z0-9_]+\.(?:share|members|emphasis))\b"
    rf"|{_INTERNAL_REF.pattern}"
)


def public_legacy_prose(text: str) -> str:
    """Redact inline references only; never run generation checks on history."""
    return _READER_REF.sub("…", text)


# Match assertions about the reader, not the mere mention of a sensitive topic.
_ASSERTED = re.compile(
    r"(?:в детстве |в прошлом )?(?:вы (?:пережили|прошли через) (?:развод|увольнение|потерю близкого)"
    r"|вас (?:оставили|бросили) (?:родители|мать|отец)|вы (?:развелись|потеряли работу)"
    r"|вам (?:поставили диагноз|диагностировали)|ваш диагноз\s*[:—]"
    r"|у вас (?:клиническая депрессия|депрессия|(?:тревожное|биполярное|паническое) расстройство|птср|сдвг))"
    r"(?=$|[\s.!,:;])"
)
_PRESUPPOSED = re.compile(
    r"(?:(?:как|почему|когда|что изменилось) )?(?:после (?:вашего |вашей )?"
    r"(?:развода|увольнения|потери работы)\s+(?:вы|вам|вас|у вас)\b"
    r"|ваш (?:диагноз|развод) (?:изменил|повлиял|отразился|сказался)\b"
    r"|вы (?:справились|жили|изменились) после (?:развода|увольнения)\b)"
)


def check_self_prose(
    body: str, rows: tuple[tuple[str, str], ...], *, asserted_signs: set[tuple[str, str]] | None = None
) -> tuple[str, ...]:
    """Optionally collect only direct positive sign statements for cross-chapter comparison."""
    if _INTERNAL_REF.search(body) or _SELF_BODY_REF.search(body) or any(key in body for key, _ in rows):
        raise SelfRefusalError("privacy", "internal_reference")
    facts = {key: json.loads(raw) for key, raw in rows}
    uncertain = False
    for part in re.findall(r"[^.!?]+[.!?]*", body.casefold()):
        sentence = " ".join(part.split())
        alternative = re.search(r"\b(?:или|либо|ли)\b", sentence)
        if not alternative and (_PRESUPPOSED.match(sentence) or ("?" not in sentence and _ASSERTED.match(sentence))):
            raise SelfRefusalError("attribution", "unsupported_personal_fact")
        pair = _PAIR.fullmatch(sentence)
        if pair:
            left, right, negative, kind = pair.groups()
            source = ":".join(sorted((_PLANETS[left], _PLANETS[right]))) + ".aspect"
            if source not in facts:
                uncertain = True
            elif (facts[source]["aspect"] == _ASPECTS[kind]) == bool(negative):
                raise SelfRefusalError("fact", "contradiction", fact_key=source)
        for match in _PLACEMENT.finditer(sentence):
            if not _DIRECT.fullmatch(sentence[: match.start()]) or sentence[match.end() :] not in ("", ".", "!"):
                uncertain = True
                continue
            prop = "sign" if match["sign"] else "house"
            source = _PLANETS[match["planet"]] + "." + prop
            if asserted_signs is not None and match["sign"] and not match["neg"]:
                asserted_signs.add((source, _SIGNS[match["sign"]]))
            fact = facts.get(source)
            if not fact:
                uncertain = True
                continue
            stated = _SIGNS[match["sign"]] if match["sign"] else int(match["house"])
            if (fact["value"] == stated) == bool(match["neg"]):
                raise SelfRefusalError("fact", "contradiction", fact_key=source)
    return ("uncertain_attribution",) if uncertain else ()


def placement_hint(fact: dict[str, object]) -> str:
    planet = next((name.title() for name, value in _PLANETS.items() if value == fact.get("body")), None)
    if planet and fact.get("property") == "sign":
        sign = next(name.title() for name, value in _SIGNS.items() if value == fact["value"])
        return f"{planet} в {sign}. "
    if planet and fact.get("property") == "house":
        return f"{planet} в {fact['value']}-м доме. "
    return ""


def eligible_draft(body: str, fact_key: str) -> bool:
    """Extra caution for forwarding only; never use this to reject prose."""
    text = body.casefold()
    if _INTERNAL_REF.search(text) or re.search(r"@|://|\bf\d+\b|\b\w+\.(?:sign|house|aspect)\b", text):
        return False
    participants = fact_key.partition(".")[0].split(":")
    if any(name in text and planet not in participants for name, planet in _PLANETS.items()):
        return False
    for part in re.findall(r"[^.!?]+[.!?]*", text):
        sentence = " ".join(part.split())
        for match in _PLACEMENT.finditer(sentence):
            prop = "sign" if match["sign"] else "house"
            if _PLANETS[match["planet"]] + "." + prop != fact_key:
                return False
        if _ASSERTED.match(sentence) or _PRESUPPOSED.match(sentence):
            return False
    return True
