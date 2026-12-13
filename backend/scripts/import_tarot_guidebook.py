"""Offline source gate for the E27 Guidebook 2.2 importer."""

import argparse
import re
from collections.abc import Callable, Sequence
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.modules.tarot.deck import Card, DeckLoadError, load_deck

SOURCE_SHA256 = "6dead47b9f8003126c2d64f648d9c476af51f0f30cd89787a90a5c2e3fd595d2"
SOURCE_PAGE_COUNT = 189


class SourceError(ValueError):
    """The source is not the expected complete Guidebook version."""


def verify_reading_pages(cards: Sequence[Card], page_count: int, read_layout: Callable[[int], str]) -> tuple[str, ...]:
    """Validate card identity before passing layouts to a section parser."""
    seen_ids: set[str] = set()
    seen_pages: set[int] = set()
    seen_codes: set[str] = set()
    layouts: list[str] = []
    for card in cards:
        page = card.source_page
        where = f"{card.id} page {page}:"
        if not 1 <= page <= page_count:
            raise SourceError(f"{where} page missing")
        if card.id in seen_ids or page in seen_pages or card.source_code in seen_codes:
            raise SourceError(f"{where} duplicate card, page, or code")
        try:
            layout = read_layout(page - 1)
        except (PdfReadError, ValueError, KeyError, TypeError) as exc:
            raise SourceError(f"{where} could not read layout") from exc
        lines = [line.strip() for line in layout.splitlines() if line.strip()]
        header = f"THE UNCONSCIOUS INTERFACE {card.source_code} / READING"
        if not lines or " ".join(lines[0].split()) != header:
            raise SourceError(f"{where} unexpected READING header or source code")
        title_cells = [cell for line in lines[1:4] for cell in re.split(r" {2,}", line)]
        if card.name not in title_cells:
            raise SourceError(f"{where} unexpected card title")
        seen_ids.add(card.id)
        seen_pages.add(page)
        seen_codes.add(card.source_code)
        layouts.append(layout)
    return tuple(layouts)


def verified_reading_layouts(source: Path, cards: Sequence[Card]) -> tuple[str, ...]:
    """Verify the same bytes that will be parsed, then extract in deck order."""
    try:
        data = source.read_bytes()
    except OSError as exc:
        raise SourceError("Could not read Guidebook 2.2 source") from exc
    if sha256(data).hexdigest() != SOURCE_SHA256:
        raise SourceError("Guidebook 2.2 SHA-256 mismatch")
    try:
        reader = PdfReader(BytesIO(data), strict=True)
        page_count = len(reader.pages)
    except (PdfReadError, ValueError) as exc:
        raise SourceError("Could not open Guidebook 2.2 PDF") from exc
    if page_count != SOURCE_PAGE_COUNT:
        raise SourceError(f"Guidebook 2.2 must have {SOURCE_PAGE_COUNT} pages; got {page_count}")
    return verify_reading_pages(cards, page_count, lambda i: reader.pages[i].extract_text(extraction_mode="layout"))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--deck", type=Path)
    parser.add_argument("--validate-only", action="store_true", required=True)
    args = parser.parse_args(argv)
    try:
        layouts = verified_reading_layouts(args.source, load_deck(args.deck))
    except (SourceError, DeckLoadError) as exc:
        parser.error(str(exc))
    print(f"Guidebook 2.2: SHA-256, {SOURCE_PAGE_COUNT} pages and {len(layouts)} READING entries verified")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
