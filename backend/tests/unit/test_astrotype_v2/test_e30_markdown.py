# ruff: noqa: RUF001
import pytest

from app.modules.astrotype_v2 import self_markdown as md


def test_source_ranges() -> None:
    raw = (
        "\r\n# Портрет\r\n\r\nНачало  \r\nстрока\r\n## Тема\r\n- раз\r\n- два\r\n\r\n"
        "> ## Нет\r\n> да\r\n\r\n### Часть\r\n~~~\r\n# Нет\r\n~~~\r\n\r\n## Тема\r\nФинал"
    )
    doc = md.parse(raw)
    assert doc == md.parse(raw)
    assert doc.source_markdown == raw
    assert [b.kind for b in doc.blocks] == ["h1", "paragraph", "h2", "list", "quote", "h3", "code", "h2", "paragraph"]
    assert [b.id for b in doc.blocks] == list(range(1, 10))
    assert all(raw[b.start : b.end] == b.raw for b in doc.blocks)
    assert doc.wire()[0] == {"id": 1, "kind": "h1", "text": "Портрет"}
    assert doc.wire()[1]["text"] == "Начало  \r\nстрока"
    assert doc.outline.title_id == 1 and doc.outline.introduction == (2,)
    assert doc.outline.chapters[0].subsections[0].body == (7,)
    assert doc.contents == ((3, "Тема"), (8, "Тема"))
    assert doc.outline.ids() == tuple(range(1, 10))


@pytest.mark.parametrize(
    ("raw", "title", "intro", "titles"),
    [
        ("Один текст.\n\nЕщё.", None, (1, 2), ()),
        ("## Сразу\nТекст", None, (), ((1, "Сразу"),)),
        ("# Название\n## Без вступления\nТекст", 1, (), ((2, "Без вступления"),)),
        ("### Вне главы\n\nТекст", None, (1, 2), ()),
        ("[id]: /path\n\nОдин\n===\n\n[id]", None, (1, 2, 3), ()),
    ],
)
def test_free_structure(
    raw: str, title: int | None, intro: tuple[int, ...], titles: tuple[tuple[int, str], ...]
) -> None:
    doc = md.parse(raw)
    assert (doc.outline.title_id, doc.outline.introduction, doc.contents) == (title, intro, titles)
    assert doc.title == ("Название" if title else "Натальный портрет личности")
    assert doc.outline.ids() == tuple(b.id for b in doc.blocks)
