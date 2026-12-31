"""PDF rendering for Astrotype v2 reports."""

# Russian print labels and Cyrillic pagination samples.
# ruff: noqa: RUF001

from __future__ import annotations

import html
import re
from typing import Any

from app.modules.astrotype_v2.segment_validation import public_legacy_prose
from app.modules.astrotype_v2.self_calculation_labels import calculation_rows


def _text(value: object, fallback: str = "") -> str:
    if isinstance(value, str) and value.strip():
        return public_legacy_prose(value.strip())
    return fallback


def _paragraphs(body: object) -> str:
    text = _text(body)
    parts = [part.strip() for part in text.split("\n\n") if part.strip()]
    if not parts and text:
        parts = [text]
    return "\n".join(f"<p>{html.escape(part)}</p>" for part in parts)


def render_v2_report_html(*, report_payload: dict[str, Any], profile_name: str = "") -> str:
    """Render a self-contained reader-facing HTML document for a natal report PDF."""

    assembled = report_payload.get("assembled_payload") or {}
    narrative = report_payload.get("narrative_payload") or {}
    reader_view = assembled.get("reader_view") if isinstance(assembled, dict) else {}
    hero = reader_view.get("hero") if isinstance(reader_view, dict) else {}
    sections = narrative.get("sections") if isinstance(narrative, dict) else []
    title = _text(hero.get("title") if isinstance(hero, dict) else None, "Натальный портрет личности")
    greeting = f"Здравствуйте, {profile_name}." if profile_name else "Здравствуйте."

    section_html: list[str] = []
    if isinstance(sections, list):
        for index, section in enumerate(sections, start=1):
            if not isinstance(section, dict):
                continue
            display = section.get("reader_display") if isinstance(section.get("reader_display"), dict) else {}
            section_title = _text(section.get("title"), f"Раздел {index}")
            eyebrow = _text(display.get("eyebrow") if isinstance(display, dict) else None, f"{index:02d}")
            subtitle = _text(display.get("subtitle") if isinstance(display, dict) else None)
            body_html = _paragraphs(section.get("body"))
            section_html.append(
                f"""
                <section class="section">
                  <div class="eyebrow">{html.escape(eyebrow)}</div>
                  <h2>{html.escape(section_title)}</h2>
                  {f'<p class="subtitle">{html.escape(subtitle)}</p>' if subtitle else ""}
                  <div class="body">{body_html}</div>
                </section>
                """
            )

    if not section_html:
        section_html.append(
            '<section class="section"><h2>Нарратив готовится</h2>'
            "<p>Базовый расчёт сохранён, нарративные разделы ещё не доступны.</p></section>"
        )

    return f"""<!doctype html>
<html lang="ru">
<head>
  <meta charset="utf-8" />
  <title>{html.escape(title)}</title>
  <style>
    @page {{ size: A4; margin: 20mm 17mm; }}
    body {{ font-family: DejaVu Sans, Arial, sans-serif; color: #172033; line-height: 1.55; }}
    .cover {{ border-bottom: 2px solid #d8b45a; margin-bottom: 24px; padding-bottom: 18px; }}
    .eyebrow {{ color: #9f7628; font-size: 11px; font-weight: 700; letter-spacing: .12em; text-transform: uppercase; }}
    h1 {{ font-size: 30px; margin: 8px 0 10px; }}
    h2 {{ font-size: 21px; margin: 8px 0 6px; page-break-after: avoid; }}
    .intro, .subtitle {{ color: #4d5a73; }}
    .section {{ page-break-inside: avoid; margin: 0 0 22px; }}
    .body p {{ margin: 0 0 10px; }}
    .footer {{ border-top: 1px solid #eadfbf; color: #7a6c4d; font-size: 11px; margin-top: 28px; padding-top: 10px; }}
  </style>
</head>
<body>
  <section class="cover">
    <div class="eyebrow">Astrotype Signature</div>
    <h1>{html.escape(title)}</h1>
    <p class="intro">{html.escape(greeting)} Ваш натальный портрет сохранён в формате PDF.</p>
  </section>
  {"".join(section_html)}
  <footer class="footer">Astrotype · Натальный портрет</footer>
</body>
</html>"""


def generate_v2_report_pdf(*, report_payload: dict[str, Any], profile_name: str = "") -> bytes:
    """Generate PDF bytes for a v2 natal report."""

    from weasyprint import HTML

    html_document = render_v2_report_html(report_payload=report_payload, profile_name=profile_name)
    pdf = HTML(string=html_document).write_pdf()
    if pdf is None:
        raise RuntimeError("WeasyPrint returned no PDF bytes")
    return bytes(pdf)


_INLINE = re.compile(r"`[^`\r\n]*`|(?<![\\*])(\*\*?)(?![\s*])([^*`\r\n]+?)(?<!\s)\1(?!\*)")


def _expert_inline(text: str, *, heading: bool = False) -> str:
    def render(match: re.Match[str]) -> str:
        if not match[1]:
            return match[0]
        if heading:
            return str(match[2])
        tag = "strong" if match[1] == "**" else "em"
        return f"<{tag}>{match[2]}</{tag}>"

    return _INLINE.sub(render, html.escape(text))


def _expert_chapters(payload: dict[str, Any]) -> str:
    # The saved outline, not the Markdown kind or heading text, determines each role.
    text = {
        block["id"]: (
            "<hr>"
            if block["kind"] == "hr"
            else html.escape(block["text"])
            if block["kind"] == "code"
            else _expert_inline(block["text"], heading=block["kind"] in {"h1", "h2", "h3"})
        )
        for block in payload["blocks"]
    }
    outline = payload["outline"]

    def paragraphs(ids: list[int]) -> str:
        return "".join(text[key] if text[key] == "<hr>" else f"<p>{text[key]}</p>" for key in ids)

    parts = [paragraphs(outline["introduction"])]
    for chapter in outline["chapters"]:
        parts.append(f"<section><h2>{text[chapter['heading_id']]}</h2>")
        parts.append(paragraphs(chapter["body"]))
        for sub in chapter["subsections"]:
            parts.append(f"<h3>{text[sub['heading_id']]}</h3>")
            parts.append(paragraphs(sub["body"]))
        parts.append("</section>")
    return "".join(parts)


def _legacy_chapters(sections: list[dict[str, Any]]) -> str:
    chapters = []
    for section in sections:
        paragraphs = "".join(f"<p>{html.escape(p)}</p>" for p in section["body"].split("\n\n") if p.strip())
        chapters.append(f"<section><h2>{html.escape(section['title'])}</h2>{paragraphs}</section>")
    notes = "".join(
        f"<section><h3>{html.escape(s['title'])}</h3><p>{html.escape(s['basis'])}</p></section>"
        for s in sections
        if s.get("basis")
    )
    references = f"<aside><h2>На чём основана интерпретация</h2>{notes}</aside>" if notes else ""
    return "".join(chapters) + references


def generate_self_pdf(edition: dict[str, Any]) -> bytes:
    """The reader already checked this publication against its frozen plan and chapter rows."""
    from weasyprint import HTML

    payload = edition["narrative_payload"]
    if "outline" in payload:
        title = _expert_inline(payload["title"], heading=True)
        content = _expert_chapters(payload)
    else:
        title = "Натальный портрет"
        content = _legacy_chapters(payload["sections"])
    rows = calculation_rows(edition["deterministic_payload"])
    appendix = "".join(f"<li>{html.escape(row)}</li>" for row in rows)
    document = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
    <title>{title}</title><style>
    @page {{ size: A4; margin: 20mm 21mm 23mm;
      @bottom-right {{ content: 'Астротип · ' counter(page); font: 9pt 'DejaVu Sans'; color: #53617b; }}
    }}
    body {{ margin: 0; font: 11pt/1.6 'DejaVu Sans', sans-serif; color: #172033; overflow-wrap: anywhere; }}
    h1, h2 {{ font-family: 'DejaVu Serif', serif; line-height: 1.24; break-after: avoid; break-inside: avoid; }}
    h1 {{ font-size: 24pt; margin: 0 0 8mm; padding-bottom: 4mm; border-bottom: 1pt solid #ad8444; }}
    h2 {{ font-size: 16pt; margin: 8mm 0 3mm; color: #293d5c; }}
    p {{ margin: 0 0 3mm; orphans: 3; widows: 3; white-space: pre-line; }}
    aside {{ break-before: page; }}
    h3 {{ break-after: avoid; margin: 6mm 0 2mm; color: #293d5c; }}
    ul {{ padding: 0; list-style: none; }}
    li {{ break-inside: avoid; padding: 2mm 0; border-bottom: .5pt solid #ddd7cc; }}
    </style></head><body><h1>{title}</h1>{content}
    <aside><h2>Карта и расчёты</h2><ul>{appendix}</ul>
    <h2>Как читать обозначения</h2>
    <p>Знак указывает участок зодиака, а дом — область жизни в трактовке карты.
    Ретроградность означает видимое движение планеты в обратную сторону.</p>
    <p>Аспект — угол между двумя точками карты. Орб показывает отклонение от точного угла.
    У сходящегося аспекта отклонение уменьшается, у расходящегося — растёт.</p></aside></body></html>"""
    data = HTML(string=document).write_pdf()
    if data is None:
        raise RuntimeError("WeasyPrint returned no PDF bytes")
    return bytes(data)
