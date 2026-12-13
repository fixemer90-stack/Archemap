"""Synthetic coordinate-layout tests, independent of the source PDF."""

# ruff: noqa: RUF001 — use the original Cyrillic headings.

import pytest
from scripts.tarot_guidebook_sections import Fragment, SectionError, parse_sections


def _fragments() -> list[Fragment]:
    return [
        Fragment(45, 600, "Архетип. "),
        Fragment(45, 600, "Учиться."),
        Fragment(45, 580, "Классический образ. Образ."),
        Fragment(45, 560, "Авторская сцена. Сцена."),
        Fragment(45, 540, "Культурная аллюзия. Аллюзия."),
        Fragment(45, 520, "Внутренний конфликт. Выбор."),
        Fragment(45, 500, "СВЕТ"),
        Fragment(310, 500, "ТЕНЬ"),
        Fragment(45, 480, "Левый свет, "),
        Fragment(310, 480, "Правая тень."),
        Fragment(45, 465, "продолжение слева."),
        Fragment(45, 440, "ПРЯМОЕ ЧТЕНИЕ"),
        Fragment(310, 440, "ПЕРЕВЁРНУТОЕ ЧТЕНИЕ"),
        Fragment(310, 420, "Обратный ход."),
        Fragment(45, 420, "Прямой ход."),
        Fragment(58, 380, "Тезис."),
        Fragment(45, 350, "ВОПРОС К СЕБЕ"),
        Fragment(45, 330, "Что делать?"),
        Fragment(530, 22, "013"),
    ]


def test_assigns_sections_by_coordinates_not_document_order() -> None:
    assert parse_sections(_fragments()) == {
        "archetype": "Учиться.",
        "classical_symbolism": "Образ.",
        "author_scene": "Сцена.",
        "cultural_reference": "Аллюзия.",
        "internal_conflict": "Выбор.",
        "light": "Левый свет, продолжение слева.",
        "shadow": "Правая тень.",
        "upright_meaning": "Прямой ход.",
        "reversed_meaning": "Обратный ход.",
        "philosophical_thesis": "Тезис.",
        "reflection_question": "Что делать?",
    }


@pytest.mark.parametrize("label", ["ТЕНЬ", "ПЕРЕВЁРНУТОЕ ЧТЕНИЕ", "Тезис.", "Что делать?"])
def test_rejects_missing_content(label: str) -> None:
    with pytest.raises(SectionError):
        parse_sections([f for f in _fragments() if f.text != label])


def test_rejects_swapped_headers() -> None:
    fragments = [Fragment(355 - f.x, f.y, f.text) if f.y == 500 else f for f in _fragments()]
    with pytest.raises(SectionError, match="columns"):
        parse_sections(fragments)


def test_excludes_only_the_known_out_of_scope_connection() -> None:
    fragments = [
        *_fragments(),
        Fragment(45, 405, "Связь с Девяткой Пентаклей. Отдельная заметка."),
        Fragment(45, 395, "Продолжение заметки."),
    ]
    with pytest.raises(SectionError, match="cross-card"):
        parse_sections(fragments)
    assert parse_sections(fragments, omit_c08_connection=True) == parse_sections(_fragments())
