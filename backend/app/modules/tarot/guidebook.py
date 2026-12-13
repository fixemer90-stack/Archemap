"""Read the exact Guidebook snapshot pinned to a saved tarot reading."""

import json
import os
import re
from collections.abc import Mapping, Sequence
from hashlib import sha256
from pathlib import Path

from app.modules.tarot.deck import load_deck

GUIDEBOOK_VERSION = "guidebook-2.2"
SOURCE_SHA256 = "6dead47b9f8003126c2d64f648d9c476af51f0f30cd89787a90a5c2e3fd595d2"
_SOURCES = {GUIDEBOOK_VERSION: SOURCE_SHA256}
_DEFAULT_ROOT = Path(__file__).parent / "resources" / "guidebooks"
SEMANTIC_FIELDS = (
    "archetype",
    "classical_symbolism",
    "author_scene",
    "cultural_reference",
    "internal_conflict",
    "light",
    "shadow",
    "upright_meaning",
    "reversed_meaning",
    "philosophical_thesis",
    "reflection_question",
)
_RECORD_FIELDS = {"card_id", "name", "source_code", "source_page", *SEMANTIC_FIELDS}
_PACKAGE_FIELDS = {"guidebook_version", "source_sha256", "resource_sha256", "records"}


class GuidebookUnavailableError(ValueError):
    """The pinned Guidebook snapshot cannot supply an exact reading."""


def canonical_json_bytes(value: object) -> bytes:
    """Canonical encoding shared by the offline builder and runtime."""
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def _unique_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in pairs:
        if key in result:
            raise GuidebookUnavailableError("Duplicate key in Guidebook snapshot")
        result[key] = value
    return result


def _verified_index(root: Path, version: str, digest: str) -> dict[str, dict[str, str]]:
    if version not in _SOURCES or not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise GuidebookUnavailableError("Unknown Guidebook version or invalid resource digest")
    try:
        data = (root / version / f"{digest}.json").read_text(encoding="utf-8")
        snapshot = json.loads(data, object_pairs_hook=_unique_object)
        deck = load_deck()
    except GuidebookUnavailableError:
        raise
    except (OSError, ValueError, RecursionError) as exc:
        raise GuidebookUnavailableError("Cannot read the pinned Guidebook snapshot") from exc
    if (
        not isinstance(snapshot, dict)
        or snapshot.keys() != _PACKAGE_FIELDS
        or snapshot["guidebook_version"] != version
        or snapshot["source_sha256"] != _SOURCES[version]
        or snapshot["resource_sha256"] != digest
    ):
        raise GuidebookUnavailableError("Guidebook snapshot metadata mismatch")

    records = snapshot["records"]
    if not isinstance(records, list) or len(records) != len(deck):
        raise GuidebookUnavailableError("Incomplete Guidebook snapshot")
    index: dict[str, dict[str, str]] = {}
    for row, card in zip(records, deck, strict=True):
        if (
            not isinstance(row, dict)
            or row.keys() != _RECORD_FIELDS
            or row["card_id"] != card.id
            or row["name"] != card.name
            or row["source_code"] != card.source_code
            or type(row["source_page"]) is not int
            or row["source_page"] != card.source_page
        ):
            raise GuidebookUnavailableError("Guidebook card mapping mismatch")
        fields: dict[str, str] = {}
        for key in SEMANTIC_FIELDS:
            value = row[key]
            if not isinstance(value, str) or not value.strip():
                raise GuidebookUnavailableError("Missing Guidebook semantic field")
            fields[key] = value
        index[card.id] = fields

    try:
        actual_digest = sha256(canonical_json_bytes(records)).hexdigest()
    except UnicodeError as exc:
        raise GuidebookUnavailableError("Guidebook snapshot is not valid UTF-8") from exc
    if actual_digest != digest:
        raise GuidebookUnavailableError("Guidebook snapshot digest mismatch")
    return index


def guide_for(
    cards: Sequence[Mapping[str, object]], version: str, digest: str, *, resource_root: Path | None = None
) -> list[dict[str, str]]:
    """Return only semantic fields in saved position order, without reading a PDF."""
    if resource_root is None:
        configured = os.environ.get("TAROT_GUIDEBOOK_RESOURCE_ROOT")
        if configured and not Path(configured).is_absolute():
            raise GuidebookUnavailableError("Guidebook resource root must be absolute")
        resource_root = Path(configured) if configured else _DEFAULT_ROOT
    index = _verified_index(resource_root, version, digest)
    result: list[dict[str, str]] = []
    for card in cards:
        card_id = card.get("id")
        if not isinstance(card_id, str) or card_id not in index:
            raise GuidebookUnavailableError("Saved card is absent from the pinned Guidebook snapshot")
        result.append(index[card_id].copy())
    return result
