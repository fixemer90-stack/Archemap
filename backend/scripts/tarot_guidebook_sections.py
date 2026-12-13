"""Coordinate-based extraction for the fixed Guidebook 2.2 layout."""

# ruff: noqa: RUF001 — the Russian headings must match the PDF verbatim.

from collections.abc import Sequence
from dataclasses import dataclass

from pypdf import PageObject

_INLINE = {
    "Архетип.": "archetype",
    "Классический образ.": "classical_symbolism",
    "Авторская сцена.": "author_scene",
    "Культурная аллюзия.": "cultural_reference",
    "Внутренний конфликт.": "internal_conflict",
}
_BLOCKS = {
    "СВЕТ": "light",
    "ТЕНЬ": "shadow",
    "ПРЯМОЕ ЧТЕНИЕ": "upright_meaning",
    "ПЕРЕВЁРНУТОЕ ЧТЕНИЕ": "reversed_meaning",
    "ВОПРОС К СЕБЕ": "reflection_question",
}


@dataclass(frozen=True, slots=True)
class Fragment:
    x: float
    y: float
    text: str


class SectionError(ValueError):
    """The page does not match the expected section layout."""


def _lines(fragments: Sequence[Fragment]) -> list[Fragment]:
    groups: dict[tuple[int, int], list[str]] = {}
    for f in fragments:
        if f.text.strip():
            groups.setdefault((round(f.x), round(f.y)), []).append(f.text)
    return [
        Fragment(x, y, " ".join("".join(text).split()))
        for (x, y), text in sorted(groups.items(), key=lambda item: (-item[0][1], item[0][0]))
    ]


def parse_sections(fragments: Sequence[Fragment], *, omit_c08_connection: bool = False) -> dict[str, str]:
    lines = _lines(fragments)
    if omit_c08_connection:
        headings = [line for line in lines if line.text.startswith("Связь с Девяткой Пентаклей.")]
        if len(headings) != 1:
            raise SectionError("unexpected C08 cross-card note")
        note = headings[0]
        theses = [line for line in lines if 45 < line.x < 100 and line.y < note.y]
        if not theses:
            raise SectionError("missing thesis below C08 cross-card note")
        lines = [line for line in lines if not theses[0].y < line.y <= note.y]
    elif any(line.text.startswith("Связь с ") for line in lines):
        raise SectionError("unexpected cross-card note")
    markers: dict[str, Fragment] = {}
    for line in lines:
        for heading, key in _INLINE.items():
            if line.text.startswith(heading):
                if key in markers:
                    raise SectionError(f"duplicate {key}")
                markers[key] = line
        if line.text in _BLOCKS:
            key = _BLOCKS[line.text]
            if key in markers:
                raise SectionError(f"duplicate {key}")
            markers[key] = line
    for key in (*_INLINE.values(), *_BLOCKS.values()):
        if key not in markers:
            raise SectionError(f"missing {key}")

    inline = list(_INLINE.values())
    light, shadow = markers["light"], markers["shadow"]
    upright, reversed_ = markers["upright_meaning"], markers["reversed_meaning"]
    question = markers["reflection_question"]
    if not (light.x < shadow.x and upright.x < reversed_.x and light.x == upright.x):
        raise SectionError("unexpected columns for light/shadow or upright/reversed")
    if not (light.y == shadow.y and upright.y == reversed_.y and light.y > upright.y > question.y > 30):
        raise SectionError("unexpected block order or row alignment")
    if any(markers[a].y <= markers[b].y for a, b in zip(inline, [*inline[1:], "light"], strict=True)):
        raise SectionError("unexpected order of inline headings")

    result: dict[str, str] = {}
    next_keys = [*inline[1:], "light"]
    for (heading, key), next_key in zip(_INLINE.items(), next_keys, strict=True):
        current = markers[key]
        inner = [line.text for line in lines if markers[next_key].y < line.y < current.y]
        result[key] = " ".join([current.text[len(heading) :].strip(), *inner]).strip()

    reading = [line for line in lines if question.y < line.y < upright.y]
    thesis = [line for line in reading if upright.x < line.x < reversed_.x]
    if not thesis or any(line.y <= thesis[0].y for line in reading if line not in thesis):
        raise SectionError("missing or overlapping philosophical_thesis")
    result["philosophical_thesis"] = " ".join(line.text for line in thesis)

    for key, start, end in (
        ("light", light, upright.y),
        ("shadow", shadow, upright.y),
        ("upright_meaning", upright, thesis[0].y),
        ("reversed_meaning", reversed_, thesis[0].y),
    ):
        block = [line for line in lines if end < line.y < start.y]
        if any(line.x not in {light.x, shadow.x, upright.x, reversed_.x} for line in block):
            raise SectionError(f"unassigned text in {key} row")
        result[key] = " ".join(line.text for line in block if line.x == start.x)
    result["reflection_question"] = " ".join(line.text for line in lines if 30 < line.y < question.y)
    for key, value in result.items():
        if not value:
            raise SectionError(f"empty {key}")
    return result


def extract_sections(page: PageObject, *, omit_c08_connection: bool = False) -> dict[str, str]:
    fragments: list[Fragment] = []

    def visit(text: str, cm: list[float], tm: list[float], _font: object, _font_size: float) -> None:
        x = tm[4] * cm[0] + tm[5] * cm[2] + cm[4]
        y = tm[4] * cm[1] + tm[5] * cm[3] + cm[5]
        fragments.append(Fragment(x, y, text))

    page.extract_text(visitor_text=visit)
    return parse_sections(fragments, omit_c08_connection=omit_c08_connection)
