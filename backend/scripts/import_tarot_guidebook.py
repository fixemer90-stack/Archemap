"""Offline source gate for the E27 Guidebook 2.2 importer."""

import argparse
import json
import re
from collections.abc import Callable, Sequence
from hashlib import sha256
from io import BytesIO
from pathlib import Path
from tempfile import NamedTemporaryFile

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.modules.tarot.deck import Card, DeckLoadError, load_deck
from scripts.tarot_guidebook_sections import SectionError, extract_sections

SOURCE_SHA256 = "6dead47b9f8003126c2d64f648d9c476af51f0f30cd89787a90a5c2e3fd595d2"
SOURCE_PAGE_COUNT = 189
GUIDEBOOK_VERSION = "guidebook-2.2"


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


def _verified_pdf(source: Path) -> PdfReader:
    """Verify the same bytes that will be parsed."""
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
    return reader


def _reading_layouts(reader: PdfReader, cards: Sequence[Card]) -> tuple[str, ...]:
    return verify_reading_pages(
        cards, len(reader.pages), lambda i: reader.pages[i].extract_text(extraction_mode="layout")
    )


def verified_reading_layouts(source: Path, cards: Sequence[Card]) -> tuple[str, ...]:
    return _reading_layouts(_verified_pdf(source), cards)


def _canonical(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")


def build_resource(source: Path, cards: Sequence[Card]) -> tuple[bytes, str]:
    reader = _verified_pdf(source)
    _reading_layouts(reader, cards)
    records: list[dict[str, str | int]] = []
    for card in cards:
        page = reader.pages[card.source_page - 1]
        try:
            fields = extract_sections(page, omit_c08_connection=(card.id, card.source_page) == ("C08", 171))
            plain_text = " ".join(page.extract_text().split())
            for key, value in fields.items():
                if value not in plain_text:
                    raise SectionError(f"{key} does not match the plain extraction")
        except (PdfReadError, ValueError, KeyError, TypeError) as exc:
            reason = str(exc) if isinstance(exc, SectionError) else "could not read sections"
            raise SourceError(f"{card.id} page {card.source_page}: {reason}") from exc
        records.append(
            dict(card_id=card.id, source_code=card.source_code, source_page=card.source_page, name=card.name, **fields)
        )
    digest = sha256(_canonical(records)).hexdigest()
    return (
        _canonical(
            dict(
                guidebook_version=GUIDEBOOK_VERSION,
                source_sha256=SOURCE_SHA256,
                resource_sha256=digest,
                records=records,
            )
        )
        + b"\n",
        digest,
    )


def write_or_check(path: Path, data: bytes, *, check: bool) -> None:
    temporary: Path | None = None
    try:
        if check:
            if path.read_bytes() != data:
                raise SourceError("Existing resource differs from the verified build")
            return
        with NamedTemporaryFile(dir=path.parent, prefix=f".{path.name}.", delete=False) as handle:
            temporary = Path(handle.name)
            handle.write(data)
        if temporary.read_bytes() != data:
            raise SourceError("Temporary resource failed readback")
        temporary.replace(path)
    except OSError as exc:
        raise SourceError("Could not read or write the Guidebook resource") from exc
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--deck", type=Path)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--validate-only", action="store_true")
    mode.add_argument("--output", type=Path)
    parser.add_argument("--check", action="store_true", help="compare --output without writing")
    args = parser.parse_args(argv)
    if args.check and args.output is None:
        parser.error("--check requires --output")
    try:
        cards = load_deck(args.deck)
        if args.validate_only:
            verified_reading_layouts(args.source, cards)
            print(f"Guidebook 2.2: SHA-256, {SOURCE_PAGE_COUNT} pages and {len(cards)} READING entries verified")
        else:
            inputs = {
                args.source.resolve(),
                Path(__file__).resolve().parents[1] / "app/modules/tarot/resources/deck-v1.json",
            }
            if args.deck:
                inputs.add(args.deck.resolve())
            if args.output.suffix != ".json" or args.output.resolve() in inputs:
                raise SourceError("--output must be a separate JSON file, not the source or deck")
            data, digest = build_resource(args.source, cards)
            write_or_check(args.output, data, check=args.check)
            print(f"Guidebook 2.2: {len(cards)} records; resource SHA-256 {digest}")
    except (SourceError, DeckLoadError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
