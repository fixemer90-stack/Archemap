"""Build the two closed Tarot messages from saved inputs only."""

import json
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from functools import cache
from pathlib import Path

from app.modules.tarot.draw import SPREADS
from app.modules.tarot.guidebook import guide_for
from app.modules.tarot.projection import project_natal

PROMPT_VERSION = "tarot-text-v5"
_SUPPORTED_VERSIONS = frozenset({"tarot-text-v2", "tarot-text-v3", "tarot-text-v4", PROMPT_VERSION})
_RESOURCES = Path(__file__).parent / "resources"


class TarotPromptError(ValueError):
    """The saved inputs cannot form the requested version of the prompt."""


@dataclass(frozen=True, slots=True)
class TarotMessages:
    system: str
    spread_block: str
    user: str


@cache
def _blocks(version: str = PROMPT_VERSION) -> dict[str, str]:
    if version not in _SUPPORTED_VERSIONS:
        raise TarotPromptError("Unknown Tarot prompt version")
    try:
        value = json.loads((_RESOURCES / f"{version}.json").read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise TarotPromptError("Tarot prompt resource is unavailable") from exc
    if (
        not isinstance(value, dict)
        or value.keys() != {"common", *SPREADS}
        or not all(isinstance(text, str) and text.strip() for text in value.values())
    ):
        raise TarotPromptError("Invalid Tarot prompt resource")
    return value


def build_messages(
    *,
    spread: str,
    question: str | None,
    cards: Sequence[Mapping[str, object]],
    chart: Mapping[str, object],
    features: Mapping[str, object],
    time_accuracy: str,
    guidebook_version: str,
    resource_sha256: str,
    prompt_version: str = PROMPT_VERSION,
    resource_root: Path | None = None,
) -> TarotMessages:
    return build_saved_messages(
        spread=spread,
        question=question,
        cards=cards,
        natal=project_natal(chart, features, time_accuracy),
        guidebook_version=guidebook_version,
        resource_sha256=resource_sha256,
        prompt_version=prompt_version,
        resource_root=resource_root,
    )


def build_saved_messages(
    *,
    spread: str,
    question: str | None,
    cards: Sequence[Mapping[str, object]],
    natal: Mapping[str, object],
    guidebook_version: str,
    resource_sha256: str,
    prompt_version: str = PROMPT_VERSION,
    resource_root: Path | None = None,
) -> TarotMessages:
    if prompt_version not in _SUPPORTED_VERSIONS or spread not in SPREADS:
        raise TarotPromptError("Unknown Tarot prompt version or spread")
    if spread == "daily":
        if question is not None:
            raise TarotPromptError("Daily Tarot has no question")
    elif question is None or not question.strip():
        raise TarotPromptError("A question is required for this spread")
    labels = SPREADS[spread].labels
    if len(cards) != len(labels):
        raise TarotPromptError("Wrong number of saved cards for spread")

    selected = guide_for(cards, guidebook_version, resource_sha256, resource_root=resource_root)
    public_cards: list[dict[str, object]] = []
    for i, (card, label, guide) in enumerate(zip(cards, labels, selected, strict=True), 1):
        position, name, orientation = card.get("position"), card.get("name"), card.get("reversed")
        if (
            type(position) is not int
            or position != i
            or card.get("label") != label
            or not isinstance(name, str)
            or not name.strip()
            or not isinstance(orientation, bool)
        ):
            raise TarotPromptError("Invalid saved Tarot card position, name, or orientation")
        public_cards.append(
            {"position": position, "label": label, "name": name, "reversed": orientation, "guide": guide}
        )
    user = json.dumps(
        {"spread": spread, "question": question, "cards": public_cards, "natal": _ordered_natal(natal)},
        ensure_ascii=False,
        separators=(",", ":"),
        allow_nan=False,
    )
    blocks = _blocks(prompt_version)
    return TarotMessages(f"{blocks['common']}\n\n{blocks[spread]}", blocks[spread], user)


def _ordered_natal(natal: Mapping[str, object]) -> dict[str, object]:
    # JSONB can reorder object keys; keep the versioned message bytes stable.
    keys = ("time_accuracy", "planets", "houses", "aspects", "balance")
    if set(natal) != set(keys) or natal["time_accuracy"] not in ("exact", "approximate", "unknown"):
        raise TarotPromptError("Invalid saved natal projection")
    result: dict[str, object] = {"time_accuracy": natal["time_accuracy"]}
    for key in keys[1:]:
        group = natal[key]
        if not isinstance(group, dict) or group.keys() != {"fields", "rows"}:
            raise TarotPromptError("Invalid saved natal group")
        result[key] = {"fields": group["fields"], "rows": group["rows"]}
    return result
