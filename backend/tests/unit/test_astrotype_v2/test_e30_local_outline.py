# ruff: noqa: RUF001
import json

import pytest

from app.modules.astrotype_v2 import self_markdown as md
from app.modules.astrotype_v2 import self_proofreading as proof
from app.modules.astrotype_v2.self_markdown import parse

SOURCE = "# Портрет\n\n##Пауза\n\nВам важноо выбирать.\n\n## Вторая\n\nТекст."


def test_legacy_valid_map_can_hide_first_chapter() -> None:
    original = parse(SOURCE)
    payload = dict(version="proof_v1", **original.outline.model_dump(), corrections=[])
    old = proof.review(SOURCE, json.dumps(payload), expected=original.digest, finish="stop")
    assert old.corrected.outline.ids() == (1, 2, 3, 4, 5)
    assert old.corrected.contents == ((4, "Вторая"),)
    assert parse(SOURCE.replace("##Пауза", "## Пауза")).contents == ((2, "Пауза"), (4, "Вторая"))


def test_local_heading_is_lossless() -> None:
    raw = "#Как выбрать\r\n\r\n##Пауза\r\n\r\n###Детали\r\n\r\nТекст.\r\n\r\n## Пауза"
    doc = md.parse_local(raw)
    assert doc.digest != parse(raw).digest
    assert doc.source_markdown == raw and doc.title == "Как выбрать"
    assert doc.contents == ((2, "Пауза"), (5, "Пауза"))
    assert doc.outline.chapters[0].subsections[0].body == (4,)
    assert doc.outline.ids() == tuple(range(1, 6))
    assert all(raw[b.start : b.end] == b.raw for b in doc.blocks)
    assert md.parse_local(SOURCE).contents == ((2, "Пауза"), (4, "Вторая"))


@pytest.mark.parametrize(
    "raw",
    [
        "#тег",
        "##123",
        "##Текст\nи продолжение",
        "> ##Нет",
        "- ##Нет",
        "`##Нет`",
        "Текст ##Нет",
        "    ##Нет",
        "~~~\n##Нет\n~~~",
        "####Далее",
        "##!",
        "\\##Нет",
    ],
)
def test_not_heading(raw: str) -> None:
    assert md.parse_local(raw).blocks == parse(raw).blocks
    assert not md.parse_local(raw).contents


def response(hint: int | None = None, *changes: dict[str, object]) -> str:
    return json.dumps(dict(version="proof_v2", title_hint=hint, corrections=changes))


def corrected(source: str, reply: str) -> md.Draft:
    return proof.review_local(source, reply, expected=md.parse_local(source).digest, finish="stop").corrected


def test_local_outline_wins() -> None:
    payload = proof.language_input(SOURCE)
    assert payload == {"blocks": md.parse_local(SOURCE).wire(), "title_candidate": None}
    change = dict(block_id=3, original="важноо", replacement="важно", reason="typo")
    result = corrected(SOURCE, response(2, change))
    assert result.contents == ((2, "Пауза"), (4, "Вторая"))
    assert result.title == "Портрет"
    assert result.source_markdown == SOURCE.replace("важноо", "важно")
    assert result.outline.ids() == (1, 2, 3, 4, 5)


def test_only_suggested_hint() -> None:
    raw = "#Пауза\n\nТекст.\n\n##Тема"
    assert proof.language_input(raw)["title_candidate"] == 1
    assert corrected(raw, response(1)).title == "Пауза"
    assert corrected(raw, response(1)).outline.introduction == (2,)
    assert corrected(raw, response(3)) == corrected(raw, response()) == md.parse_local(raw)
    assert corrected("Текст.", response(1)).outline.title_id is None


@pytest.mark.parametrize(
    "bad", [{"chapters": []}, {"title_id": 1}, {"version": "proof_v1"}, {"title_hint": True}, {"title_hint": "1"}]
)
def test_no_external_map(bad: dict[str, object]) -> None:
    with pytest.raises(ValueError):
        corrected(SOURCE, json.dumps(json.loads(response()) | bad))


def test_contract_isolation() -> None:
    with pytest.raises(ValueError, match="stale_source"):
        proof.review_local(SOURCE, response(), expected=parse(SOURCE).digest, finish="stop")
    with pytest.raises(ValueError, match="incomplete_proof"):
        proof.review_local(SOURCE, response(), expected=md.parse_local(SOURCE).digest, finish="length")
    with pytest.raises(ValueError):
        proof.review(SOURCE, response(), expected=parse(SOURCE).digest, finish="stop")
    with pytest.raises(ValueError):
        corrected(SOURCE, response()[:-1] + ',"version":"proof_v2"}')


def test_corrected_title_without_structure_change() -> None:
    raw = "##Темма\n\nТекст."
    change = dict(block_id=1, original="Темма", replacement="Тема", reason="typo")
    assert corrected(raw, response(None, change)).contents == ((1, "Тема"),)
    with pytest.raises(ValueError):
        corrected("#Темма", response(None, change | {"replacement": "Новая тема"}))
    with pytest.raises(ValueError):
        corrected(raw, response(None, change | {"replacement": "Марс"}))


def test_language_messages() -> None:
    system, payload = proof.language_messages(SOURCE)
    assert system["role"] == "system" and payload["role"] == "user"
    assert "proof_v2" in system["content"] and "title_hint" in system["content"]
    assert "chapters" not in system["content"] and "важноо" not in system["content"]
    assert json.loads(payload["content"]) == proof.language_input(SOURCE)
