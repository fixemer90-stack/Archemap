"""Offline Guidebook source verification; no author's text is needed in CI."""

from dataclasses import replace
from hashlib import sha256
from io import BytesIO
from pathlib import Path

import pytest
from pypdf import PdfWriter
from scripts import import_tarot_guidebook as importer

from app.modules.tarot.deck import Card, load_deck


def _reading(card: Card) -> str:
    return f"THE UNCONSCIOUS INTERFACE    {card.source_code} / READING\n\n{card.name}    K\n"


@pytest.mark.parametrize("corruption", ["swapped", "not_reading", "title", "duplicate", "missing"])
def test_source_identity_mismatches_fail_closed(corruption: str) -> None:
    king, queen = load_deck()[62:64]
    cards = (replace(king, source_page=1), replace(queen, source_page=2))
    pages = [_reading(king), _reading(queen)]
    if corruption == "swapped":
        pages.reverse()
    elif corruption == "not_reading":
        pages[0] = pages[0].replace("/ READING", "/ PROFILE")
    elif corruption == "title":
        pages[0] = pages[0].replace(king.name, queen.name)
    elif corruption == "duplicate":
        cards = cards[0], replace(cards[1], source_page=1)
    else:
        pages.pop()

    with pytest.raises(importer.SourceError, match=r"page [12]:"):
        importer.verify_reading_pages(cards, len(pages), pages.__getitem__)


def test_source_identity_keeps_deck_order_not_pdf_order() -> None:
    king, queen = load_deck()[62:64]
    cards = (replace(king, source_page=2), replace(queen, source_page=1))
    pages = [_reading(queen), _reading(king)]
    assert importer.verify_reading_pages(cards, 2, pages.__getitem__) == (pages[1], pages[0])


def test_wrong_digest_prevents_pdf_parsing(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "not-the-book.pdf"
    source.write_bytes(b"not a PDF")

    def forbidden(_: BytesIO) -> None:
        pytest.fail("must not parse a PDF with the wrong digest")

    monkeypatch.setattr(importer, "PdfReader", forbidden)
    with pytest.raises(importer.SourceError, match="SHA-256"):
        importer.verified_reading_layouts(source, load_deck())


def test_wrong_page_count_fails_before_mapping(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "tiny.pdf"
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    writer.write(source)
    monkeypatch.setattr(importer, "SOURCE_SHA256", sha256(source.read_bytes()).hexdigest())
    with pytest.raises(importer.SourceError, match="189 pages"):
        importer.verified_reading_layouts(source, load_deck())


def test_check_compares_without_replacing_resource(tmp_path: Path) -> None:
    output = tmp_path / "guidebook.json"
    importer.write_or_check(output, b"old", check=False)
    importer.write_or_check(output, b"old", check=True)
    with pytest.raises(importer.SourceError, match="differs"):
        importer.write_or_check(output, b"new", check=True)
    assert output.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [output]


def test_failed_build_leaves_resource_unchanged(tmp_path: Path) -> None:
    output, source = tmp_path / "guidebook.json", tmp_path / "wrong.pdf"
    output.write_bytes(b"old")
    source.write_bytes(b"wrong")
    with pytest.raises(SystemExit, match="2"):
        importer.main(["--source", str(source), "--output", str(output)])
    assert output.read_bytes() == b"old"
    assert set(tmp_path.iterdir()) == {output, source}


def test_failed_atomic_replace_cleans_temporary_file(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    output = tmp_path / "guidebook.json"
    output.write_bytes(b"old")

    def fail(_self: Path, _target: Path) -> Path:
        raise OSError("replacement denied")

    monkeypatch.setattr(Path, "replace", fail)
    with pytest.raises(importer.SourceError, match="Could not read or write"):
        importer.write_or_check(output, b"new", check=False)
    assert output.read_bytes() == b"old"
    assert list(tmp_path.iterdir()) == [output]
