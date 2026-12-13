"""Deterministic draw-v1: choose cards before interpretation."""

from dataclasses import dataclass
from hashlib import sha256
from types import MappingProxyType
from typing import Literal, TypedDict
from uuid import UUID

from app.modules.tarot.deck import DECK_VERSION, load_deck

DRAW_VERSION = "draw-v1"
_U32_SPACE = 1 << 32


@dataclass(frozen=True, slots=True)
class Spread:
    kind: Literal["question", "daily"]
    labels: tuple[str, ...]


SPREADS = MappingProxyType(
    {
        "single": Spread("question", ("Ответ на вопрос",)),
        "situation": Spread("question", ("Ситуация", "Препятствие", "Совет")),
        "relationship": Spread("question", ("Я", "Другой человек", "Что между нами")),
        "daily": Spread("daily", ("Карта дня",)),
    }
)


class DrawnCard(TypedDict):
    position: int
    label: str
    id: str
    name: str
    reversed: bool


def _sample_u32(prefix: str, tag: str, position: int, attempt: int) -> int:
    message = f"{prefix}|{tag}|{position}|{attempt}".encode()
    return int.from_bytes(sha256(message).digest()[:4], "big")


def _uniform(reading_id: UUID, spread: str, tag: str, position: int, n: int) -> int:
    prefix = f"e27/v1|{DECK_VERSION}|{reading_id}|{spread}"
    limit = _U32_SPACE - _U32_SPACE % n
    attempt = 0
    while True:
        x = _sample_u32(prefix, tag, position, attempt)
        if x < limit:
            return x % n
        attempt += 1


def draw(reading_id: UUID, spread: str) -> list[DrawnCard]:
    """Return a fresh JSON-ready snapshot for a new server-owned reading UUID."""
    if spread not in SPREADS:
        raise ValueError(f"Unknown tarot spread: {spread}")
    remaining = list(load_deck())
    result: list[DrawnCard] = []
    for i, label in enumerate(SPREADS[spread].labels):
        card = remaining.pop(_uniform(reading_id, spread, "card", i, len(remaining)))
        result.append(
            DrawnCard(
                position=i + 1,
                label=label,
                id=card.id,
                name=card.name,
                reversed=_uniform(reading_id, spread, "flip", i, 100) < 33,
            )
        )
    return result
