# ruff: noqa: RUF001
import json
from typing import Any

import pytest

from app.modules.astrotype_v2 import self_proofreading as proof
from app.modules.astrotype_v2.self_markdown import parse

RAW = "# Анализ\r\n\r\nСлово 自由 означает свободу.\r\n\r\n## Пауза\r\nВам важноо сохранять 自由 выбора.  \r\n"


def edit(original: str, replacement: str, block: int = 4) -> dict[str, Any]:
    return dict(block_id=block, original=original, replacement=replacement, reason="typo")


def packet(*changes: dict[str, Any]) -> dict[str, Any]:
    return dict(version="proof_v1", **parse(RAW).outline.model_dump(), corrections=changes)


def review(raw: str, data: dict[str, Any]) -> proof.Candidate:
    return proof.review(raw, json.dumps(data), expected=parse(raw).digest, finish="stop")


def test_exact_candidate() -> None:
    p = packet(edit("важноо", "важно"), dict(edit("自由", "свободу"), reason="accidental_language"))
    candidate = review(RAW, p)
    assert candidate.original.source_markdown == RAW
    assert candidate.corrected.source_markdown == RAW.replace("важноо", "важно").replace(
        "自由 выбора", "свободу выбора"
    )
    assert candidate.corrected.contents == ((3, "Пауза"),)
    assert review(RAW, packet()).corrected == parse(RAW)


def test_heading_repair() -> None:
    text = "##Пауза\n\nТекст."
    data = packet() | dict(title_id=None, introduction=[], chapters=[dict(heading_id=1, body=[2], subsections=[])])
    assert review(text, data).corrected.contents == ((1, "Пауза"),)
    with pytest.raises(ValueError):
        review("Предложение.\n\nТекст.", data)


@pytest.mark.parametrize(
    "bad",
    [
        dict(extra=True),
        dict(title_id=True),
        dict(title_id="1"),
        dict(introduction=[]),
        dict(introduction=[2, 2]),
        dict(introduction=[3]),
        dict(title_id=2, introduction=[1]),
        dict(version="v2"),
        dict(chapters=[dict(heading_id=3, body=[4], subsections=[], extra=True)]),
        dict(corrections=None),
    ],
)
def test_bad_packet(bad: dict[str, Any]) -> None:
    with pytest.raises(ValueError):
        review(RAW, packet() | bad)


@pytest.mark.parametrize(
    "changes",
    [
        [edit("важноо", "важно", 99)],
        [edit("а", "я")],
        [edit("Важноo", "важно")],
        [edit("важноо", "важно"), edit("жноо", "жно")],
        [edit("важноо", "важно"), edit("Вам", "**вам**")],
        [edit("Вам", "Вы\n## Новое")],
        [edit("Вам", "")],
        [edit("Вам", "Вам\x00")],
        [edit("Вам", "<img>")],
    ],
)
def test_atomic(changes: list[dict[str, Any]]) -> None:
    with pytest.raises(ValueError):
        review(RAW, packet(*changes))
    assert review(RAW, packet()).corrected.source_markdown == RAW


@pytest.mark.parametrize(
    ("old", "new"),
    [
        ("Марс", "Луна"),
        ("Овна", "Льва"),
        ("12", "14"),
        ("градусов", "минут"),
        ("не", "уже"),
        ("Мар", "Кар"),
        ("точка", "Марс"),
    ],
)
def test_protected(old: str, new: str) -> None:
    raw = RAW.replace("Вам важноо", "Марс у Овна 12 градусов не точка")
    with pytest.raises(ValueError):
        review(raw, packet(edit(old, new)))


@pytest.mark.parametrize("kind", ["stale", "length", "invalid", "duplicate", "private"])
def test_reject(kind: str) -> None:
    raw = json.dumps(packet())
    if kind == "invalid":
        raw = raw[:-1]
    if kind == "duplicate":
        raw = '{"title_id":1,' + raw[1:]
    if kind == "private":
        raw = '{"secret":"PRIVATE"}'
    with pytest.raises(ValueError) as err:
        proof.review(
            RAW,
            raw,
            expected=parse(RAW + "x" if kind == "stale" else RAW).digest,
            finish="length" if kind == "length" else "stop",
        )
    assert "PRIVATE" not in str(err.value)
    assert err.value.__context__ is None


def test_semantic_review_still_needed() -> None:
    # A formally valid substitution can still invert a claim. Never auto-publish.
    raw = RAW.replace("важноо", "легко")
    assert "сложно" in review(raw, packet(edit("легко", "сложно"))).corrected.source_markdown


@pytest.mark.parametrize(
    "before,after", [("[сайт](https://safe.test)", "safe"), ("`safe`", "safe"), ("**safe**", "safe")]
)
def test_inline_syntax(before: str, after: str) -> None:
    raw = RAW.replace("важноо", before)
    with pytest.raises(ValueError):
        review(raw, packet(edit(after, " changed ")))


def test_documented_example() -> None:
    import re
    from pathlib import Path

    path = Path(__file__).resolve().parents[4] / "docs/features/E30-self-editorial/S03-technical-proofreading.md"
    data, reply = re.findall(r"```json\n(.*?)\n```", path.read_text(encoding="utf-8"), re.S)
    blocks = json.loads(data)
    marks = {"h1": "# ", "h2": "## ", "h3": "### "}
    source = "\n\n".join(marks.get(b["kind"], "") + b["text"] for b in blocks)
    assert parse(source).wire() == blocks
    result = review(source, json.loads(reply))
    assert result.corrected.source_markdown == source.replace("自由", "свободу")
    assert result.corrected.outline == result.original.outline


@pytest.mark.parametrize(("bad", "good"), [("домойй", "домой"), ("девушкее", "девушке"), ("ракетта", "ракета")])
def test_ordinary_words(bad: str, good: str) -> None:
    raw = RAW.replace("важноо", bad)
    assert review(raw, packet(edit(bad, good))).corrected.source_markdown == raw.replace(bad, good)


@pytest.mark.parametrize(
    ("bad", "good"), [("квадрат", "секстиль"), ("весы", "овен"), ("град", "мин"), ("узел", "мост")]
)
def test_chart_terms(bad: str, good: str) -> None:
    raw = RAW.replace("важноо", bad)
    with pytest.raises(ValueError):
        review(raw, packet(edit(bad, good)))
