"""Contract tests for the versioned E27 deck and draw."""

import json
import os
import subprocess
import sys
from dataclasses import astuple
from pathlib import Path
from typing import Any
from uuid import UUID

import pytest

from app.modules.tarot import draw as draw_module
from app.modules.tarot.deck import DeckLoadError, load_deck

REPO = Path(__file__).resolve().parents[3]
REGISTRY = REPO / "docs/features/E27-tarot/DECK.md"


def test_deck_matches_all_78_registry_entries() -> None:
    rows = [
        [cell.strip().strip("`") for cell in line.split("|")[1:-1]]
        for line in REGISTRY.read_text(encoding="utf-8").splitlines()
        if line.startswith("|") and line.split("|")[1].strip().isdigit()
    ]
    deck = load_deck()
    expected_ids = [f"M{i:02}" for i in range(22)] + [f"{suit}{i:02}" for suit in "CKSW" for i in range(1, 15)]
    assert [card.id for card in deck] == expected_ids
    assert [card.index for card in deck] == list(range(78))
    assert [astuple(card) for card in deck] == [
        (int(index), card_id, name, filename, digest, code, int(page))
        for index, card_id, name, filename, digest, code, page in rows
    ]


@pytest.mark.parametrize("defect", ["duplicate", "missing", "reordered", "swapped_codes"])
def test_rejects_damaged_catalog(tmp_path: Path, defect: str) -> None:
    source = REPO / "backend/app/modules/tarot/resources/deck-v1.json"
    rows: list[dict[str, Any]] = json.loads(source.read_text(encoding="utf-8"))
    if defect == "duplicate":
        rows[1] = rows[0]
    elif defect == "missing":
        del rows[1]
    elif defect == "reordered":
        rows[0], rows[1] = rows[1], rows[0]
    else:
        rows[34]["source_code"], rows[35]["source_code"] = (rows[35]["source_code"], rows[34]["source_code"])
    broken = tmp_path / source.name
    broken.write_text(json.dumps(rows), encoding="utf-8")
    with pytest.raises(DeckLoadError, match="deck-v1"):
        load_deck(broken)


def test_reports_missing_catalog_as_version_error(tmp_path: Path) -> None:
    with pytest.raises(DeckLoadError, match="deck-v1"):
        load_deck(tmp_path / "absent.json")


READING_ID = UUID("00000000-0000-4000-8000-000000000001")
VECTORS = {
    "single": ("question", ("Ответ на вопрос",), ("M09",), (19,)),
    "situation": ("question", ("Ситуация", "Препятствие", "Совет"), ("M16", "S13", "W05"), (33, 13, 66)),
    "relationship": ("question", ("Я", "Другой человек", "Что между нами"), ("S06", "S04", "K11"), (94, 52, 94)),
    "daily": ("daily", ("Карта дня",), ("M13",), (43,)),
}


def test_spread_definitions() -> None:
    module = draw_module
    assert {key: (value.kind, value.labels) for key, value in module.SPREADS.items()} == {
        key: (kind, labels) for key, (kind, labels, _, _) in VECTORS.items()
    }


@pytest.mark.parametrize("spread", list(VECTORS))
def test_draw_vector(spread: str) -> None:
    module = draw_module
    _, labels, ids, flips = VECTORS[spread]
    names = {card.id: card.name for card in load_deck()}
    result = module.draw(READING_ID, spread)
    assert result == [
        {"position": i + 1, "label": label, "id": card_id, "name": names[card_id], "reversed": flip < 33}
        for i, (label, card_id, flip) in enumerate(zip(labels, ids, flips, strict=True))
    ]
    assert [module._uniform(READING_ID, spread, "flip", i, 100) for i in range(len(ids))] == list(flips)


def test_draw_vectors_are_stable_across_processes(tmp_path: Path) -> None:
    code = (
        "import json; from uuid import UUID; from app.modules.tarot.draw import draw; "
        f"print(json.dumps({{s: [(c['id'], c['reversed']) for c in draw(UUID('{READING_ID}'), s)] "
        f"for s in {list(VECTORS)!r}}}))"
    )
    expected = {
        key: [[card, r < 33] for card, r in zip(ids, flips, strict=True)] for key, (_, _, ids, flips) in VECTORS.items()
    }
    for seed in ("1", "2"):
        output = subprocess.check_output(  # noqa: S603 - fixed interpreter and test vectors
            [sys.executable, "-c", code],
            cwd=tmp_path,
            text=True,
            timeout=30,
            env={**os.environ, "PYTHONHASHSEED": seed, "PYTHONPATH": str(REPO / "backend")},
        )
        assert json.loads(output) == expected


def test_unknown_spread_fails_before_deck_selection(monkeypatch: pytest.MonkeyPatch) -> None:
    module = draw_module

    def forbidden() -> None:
        pytest.fail("must not load a deck for an unknown spread")

    monkeypatch.setattr(module, "load_deck", forbidden)
    with pytest.raises(ValueError, match="spread"):
        module.draw(READING_ID, "unknown")


def test_rejection_sampling_and_flip_boundaries(monkeypatch: pytest.MonkeyPatch) -> None:
    module = draw_module
    samples = iter((0, 4294967295, 32, 0, 33, 0, 99))
    calls: list[tuple[str, str, int, int]] = []

    def sample(prefix: str, tag: str, position: int, attempt: int) -> int:
        calls.append((prefix, tag, position, attempt))
        return next(samples)

    monkeypatch.setattr(module, "_sample_u32", sample)
    result = module.draw(READING_ID, "situation")
    assert [card["id"] for card in result] == ["M00", "M01", "M02"]
    assert [card["reversed"] for card in result] == [True, False, False]
    assert calls == [
        (f"e27/v1|deck-v1|{READING_ID}|situation", *suffix)
        for suffix in (
            ("card", 0, 0),
            ("flip", 0, 0),
            ("flip", 0, 1),
            ("card", 1, 0),
            ("flip", 1, 0),
            ("card", 2, 0),
            ("flip", 2, 0),
        )
    ]


def test_draw_returns_fresh_records_and_does_not_mutate_deck() -> None:
    module = draw_module
    before = tuple(astuple(card) for card in load_deck())
    result = module.draw(READING_ID, "situation")
    assert result == module.draw(READING_ID, "situation")
    assert len({card["id"] for card in result}) == 3
    result[0]["name"] = "edited"
    result.pop()
    assert tuple(astuple(card) for card in load_deck()) == before
    assert module.draw(READING_ID, "situation")[0]["name"] == "Башня"
