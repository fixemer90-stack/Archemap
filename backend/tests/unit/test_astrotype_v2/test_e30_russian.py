# ruff: noqa: RUF001
import json

import pytest

from app.modules.astrotype_v2 import self_proofreading as pf
from app.modules.astrotype_v2.self_markdown import parse_local


@pytest.mark.parametrize(
    ("source", "before", "after"),
    [
        ("Солнце в Virgo", "Virgo", "Деве"),
        ("Mars в Taurus", "Mars", "Марс"),
        ("Venus и Moon", "Moon", "Луна"),
        ("аспект square", "square", "квадрат"),
    ],
)
def test_translation(source: str, before: str, after: str) -> None:
    assert apply(source, before, after) == source.replace(before, after)


@pytest.mark.parametrize(
    ("source", "before", "after"),
    [
        ("Солнце в Virgo", "Virgo", "Весах"),
        ("Mars", "Mars", "Плутон"),
        ("Марс", "Марс", "Mars"),
        ("Virgo", "Virgo", "Деве не"),
        ("square", "square", "тригон"),
        ("Virgo", "Virgo", "Деве возможно"),
    ],
)
def test_no_substitution(source: str, before: str, after: str) -> None:
    with pytest.raises(ValueError):
        apply(source, before, after)


def apply(source: str, before: str, after: str) -> str:
    raw = json.dumps(
        dict(
            version="proof_v2",
            title_hint=None,
            corrections=[dict(block_id=1, original=before, replacement=after, reason="accidental_language")],
        )
    )
    kwargs = dict(expected=parse_local(source).digest, finish="stop")
    with pytest.raises(ValueError):
        pf.review_local(source, raw, expected=kwargs["expected"], finish=kwargs["finish"])
    return pf.review_local(
        source, raw, expected=kwargs["expected"], finish=kwargs["finish"], russian=True
    ).corrected.source_markdown


def test_labels_copy_only() -> None:
    from app.modules.astrotype_v2.self_calculation_labels import expert_labels

    facts: list[dict[str, object]] = [
        dict(body="Sun", property="sign", value="Virgo"),
        dict(participants=["Venus", "Mars"], aspect="square", orb=0.25, applying=False),
    ]
    assert expert_labels(facts) == [
        dict(body="Солнце", property="Знак", value="Дева"),
        dict(participants=["Венера", "Марс"], aspect="квадрат", orb=0.25, applying=False),
    ]
    assert facts[1]["participants"] == ["Venus", "Mars"]
