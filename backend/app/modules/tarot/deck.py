"""The versioned, ordered E27 deck catalog."""

import json
import re
from dataclasses import dataclass
from functools import cache
from pathlib import Path

DECK_VERSION = "deck-v1"
_RESOURCE = Path(__file__).parent / "resources" / f"{DECK_VERSION}.json"
_CARD_CODES = tuple((f"M{i:02}", f"MAJ.{i:02}") for i in range(22)) + tuple(
    (f"{suit}{i:02}", f"{prefix}.{rank}")
    for suit, prefix in (("C", "PEN"), ("K", "CUP"), ("S", "SWO"), ("W", "WAN"))
    for i, rank in enumerate((*[f"{n:02}" for n in range(1, 11)], "PA", "KN", "KI", "QU"), 1)
)


class DeckLoadError(ValueError):
    """The requested catalog version cannot be loaded in full."""


@dataclass(frozen=True, slots=True)
class Card:
    index: int
    id: str
    name: str
    source_png: str
    source_sha256: str
    source_code: str
    source_page: int


def _read_deck(path: Path) -> tuple[Card, ...]:
    try:
        rows = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise DeckLoadError(f"Cannot load {DECK_VERSION}") from exc
    if not isinstance(rows, list) or len(rows) != len(_CARD_CODES):
        raise DeckLoadError(f"Invalid card count for {DECK_VERSION}")

    cards: list[Card] = []
    for index, (row, (card_id, code)) in enumerate(zip(rows, _CARD_CODES, strict=True)):
        try:
            card = Card(**row)
        except TypeError as exc:
            raise DeckLoadError(f"Invalid {DECK_VERSION} entry at index {index}") from exc
        if (
            type(card.index) is not int
            or card.index != index
            or card.id != card_id
            or card.source_code != code
            or not isinstance(card.name, str)
            or not card.name.strip()
            or not isinstance(card.source_png, str)
            or not card.source_png.endswith(".png")
            or any(sep in card.source_png for sep in ("/", "\\", ":"))
            or not isinstance(card.source_sha256, str)
            or not re.fullmatch(r"[0-9a-f]{64}", card.source_sha256)
            or type(card.source_page) is not int
            or not 1 <= card.source_page <= 189
        ):
            raise DeckLoadError(f"Invalid {DECK_VERSION} entry at index {index}")
        cards.append(card)

    if (
        len({card.source_png for card in cards}) != len(cards)
        or len({card.source_sha256 for card in cards}) != len(cards)
        or len({card.source_page for card in cards}) != len(cards)
    ):
        raise DeckLoadError(f"Duplicate source reference in {DECK_VERSION}")
    return tuple(cards)


@cache
def _packaged_deck() -> tuple[Card, ...]:
    return _read_deck(_RESOURCE)


def load_deck(path: Path | None = None) -> tuple[Card, ...]:
    """Load the immutable packaged deck, or validate an explicit file offline."""
    return _packaged_deck() if path is None else _read_deck(path)
