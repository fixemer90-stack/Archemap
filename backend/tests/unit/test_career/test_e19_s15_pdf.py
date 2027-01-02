# ruff: noqa: RUF001
"""E19-15.07: extract the published edition from real Career PDFs."""

from io import BytesIO
from typing import Any

import pytest
from pypdf import PdfReader

from app.modules.astrotype_v2.self_markdown import parse_local
from app.modules.career.pdf import generate_career_report_pdf, render_career_report_html

EXAMPLE = (
    "# Работа на своих условиях\n\nВы замечаете **детали**.\n\n"
    "## Выбор\n\nСначала сравните задачи.\n\n### Практика\n\nОбсудите сроки.\n\n"
    "## Выбор\n\nЗатем оцените нагрузку.\n\n### Практика\n\nЗапишите результат."
)


def _report(source: str) -> dict[str, Any]:
    doc = parse_local(source)
    return {
        "status": "ready",
        "assembled_payload": {
            "contract_version": "career_expert_document_v1",
            "blocks": doc.wire(),
            "outline": doc.outline.model_dump(mode="json"),
        },
        "narrative_payload": {"original": "Черновик", "answers": ["Правки"]},
    }


def _pages(source: str) -> list[str]:
    data = generate_career_report_pdf(report_payload=_report(source), profile_name="Имя профиля")
    pages = []
    for number, page in enumerate(PdfReader(BytesIO(data)).pages, 1):
        text = page.extract_text().strip()
        footer = f"Астротип · {number}"
        assert text.endswith(footer)
        pages.append(" ".join(text.removesuffix(footer).split()))
    return pages


def test_published_text_including_repeated_headings() -> None:
    assert _pages(EXAMPLE) == [
        "Работа на своих условиях Вы замечаете детали. "
        "Выбор Сначала сравните задачи. Практика Обсудите сроки. "
        "Выбор Затем оцените нагрузку. Практика Запишите результат."
    ]
    html = render_career_report_html(report_payload=_report(EXAMPLE))
    assert "<strong>детали</strong>" in html
    assert html.count("<h2>Выбор</h2>") == html.count("<h3>Практика</h3>") == 2


def test_heading_free_publication_has_no_synthetic_title_or_active_markup() -> None:
    source = 'Работа & отдых.\n\n<img src="file:///unused">'
    assert _pages(source) == ['Работа & отдых. <img src="file:///unused">']
    html = render_career_report_html(report_payload=_report(source))
    assert "<h1>" not in html and "<img" not in html


def _long_document() -> str:
    body = " ".join(f"Задача {i}. Обсудите сроки и доступные ресурсы." for i in range(120))
    return f"# Условия работы\n\n{body}\n\n## Выбор\n\nСравните варианты.\n\n### Практика\n\n{body}"


def test_long_paragraphs_flow_without_loss_or_detached_headings() -> None:
    source = _long_document()
    pages = _pages(source)
    assert len(pages) >= 3
    assert all(pages)
    assert " ".join(pages) == " ".join(block.text for block in parse_local(source).blocks)
    assert any("Выбор Сравните варианты." in page for page in pages)
    assert any("Практика Задача 0." in page for page in pages)


def test_incomplete_outline_cannot_silently_truncate_a_publication() -> None:
    report = _report(EXAMPLE)
    report["assembled_payload"]["outline"]["chapters"].pop()
    with pytest.raises(ValueError):
        render_career_report_html(report_payload=report)
