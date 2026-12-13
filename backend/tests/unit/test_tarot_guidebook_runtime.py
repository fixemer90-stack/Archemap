"""Exercise the runtime contract without a source PDF or external provider."""

import json
from hashlib import sha256
from pathlib import Path
from uuid import UUID

import pytest

from app.modules.tarot.deck import load_deck
from app.modules.tarot.draw import draw
from app.modules.tarot.guidebook import (
    GUIDEBOOK_VERSION,
    SEMANTIC_FIELDS,
    SOURCE_SHA256,
    GuidebookUnavailableError,
    guide_for,
)


def _build(root: Path, edition: str, *, defect: str = "") -> tuple[str, Path]:
    rows = [
        {
            "card_id": card.id,
            "name": card.name,
            "source_code": card.source_code,
            "source_page": card.source_page,
            **{field: f"{edition} {card.id} {field}" for field in SEMANTIC_FIELDS},
        }
        for card in load_deck()
    ]
    if defect == "swapped":
        rows[34]["source_code"], rows[35]["source_code"] = rows[35]["source_code"], rows[34]["source_code"]
    if defect == "missing":
        rows.pop()
    if defect == "empty":
        rows[-1]["light"] = "  "
    if defect == "extra":
        rows[-1]["notes"] = "private data"
    digest = sha256(json.dumps(rows, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if defect == "altered":
        rows[-1]["light"] = "changed after signing"
    target = root / GUIDEBOOK_VERSION / f"{digest}.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "guidebook_version": GUIDEBOOK_VERSION,
                "source_sha256": "0" * 64 if defect == "source" else SOURCE_SHA256,
                "resource_sha256": digest,
                "records": rows,
            }
        ),
        encoding="utf-8",
    )
    return digest, target


@pytest.mark.parametrize(
    "spread,ids",
    [
        ("single", ["M09"]),
        ("daily", ["M13"]),
        ("situation", ["M16", "S13", "W05"]),
        ("relationship", ["S06", "S04", "K11"]),
    ],
)
def test_guide_projects_only_requested_cards_in_saved_order(tmp_path: Path, spread: str, ids: list[str]) -> None:
    digest, _ = _build(tmp_path, "original")
    cards = draw(UUID("00000000-0000-4000-8000-000000000001"), spread)
    original_orientation = [card["reversed"] for card in cards]
    result = guide_for(cards, GUIDEBOOK_VERSION, digest, resource_root=tmp_path)
    assert result == [{key: f"original {cid} {key}" for key in SEMANTIC_FIELDS} for cid in ids]
    assert [card["reversed"] for card in cards] == original_orientation
    result[0]["light"] = "mutated"
    assert guide_for(cards, GUIDEBOOK_VERSION, digest, resource_root=tmp_path)[0]["light"] != "mutated"


def test_pinned_digest_does_not_fall_forward(tmp_path: Path) -> None:
    old, old_path = _build(tmp_path, "old")
    new, _ = _build(tmp_path, "new")
    cards = [{"id": "M16"}]
    assert guide_for(cards, GUIDEBOOK_VERSION, old, resource_root=tmp_path)[0]["light"] == "old M16 light"
    assert guide_for(cards, GUIDEBOOK_VERSION, new, resource_root=tmp_path)[0]["light"] == "new M16 light"
    old_path.unlink()
    with pytest.raises(GuidebookUnavailableError):
        guide_for(cards, GUIDEBOOK_VERSION, old, resource_root=tmp_path)


@pytest.mark.parametrize("defect", ["swapped", "missing", "empty", "extra", "altered", "source"])
def test_rejects_bad_resource_even_on_request_for_unaffected_card(tmp_path: Path, defect: str) -> None:
    digest, _ = _build(tmp_path, "original", defect=defect)
    with pytest.raises(GuidebookUnavailableError):
        guide_for([{"id": "M00"}], GUIDEBOOK_VERSION, digest, resource_root=tmp_path)


@pytest.mark.parametrize("item", [{}, {"id": "invalid"}, {"id": []}])
def test_rejects_missing_or_unknown_saved_card(tmp_path: Path, item: dict[str, object]) -> None:
    digest, _ = _build(tmp_path, "original")
    with pytest.raises(GuidebookUnavailableError):
        guide_for([item], GUIDEBOOK_VERSION, digest, resource_root=tmp_path)


@pytest.mark.parametrize("version,digest", [("../guidebook-2.2", "0" * 64), (GUIDEBOOK_VERSION, "../escape")])
def test_rejects_invalid_identifiers(tmp_path: Path, version: str, digest: str) -> None:
    with pytest.raises(GuidebookUnavailableError):
        guide_for([{"id": "M00"}], version, digest, resource_root=tmp_path)
