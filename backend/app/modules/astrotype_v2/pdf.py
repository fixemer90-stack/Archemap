"""PDF rendering for Astrotype v2 reports."""

# Russian print labels and Cyrillic pagination samples.
# ruff: noqa: RUF001

from __future__ import annotations

import html
from typing import Any

from app.modules.astrotype_v2.segment_validation import public_legacy_prose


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


_NAMES = {
    "Sun": "Солнце",
    "Moon": "Луна",
    "Mercury": "Меркурий",
    "Venus": "Венера",
    "Mars": "Марс",
    "Jupiter": "Юпитер",
    "Saturn": "Сатурн",
    "Uranus": "Уран",
    "Neptune": "Нептун",
    "Pluto": "Плутон",
    "North Node": "Северный узел",
    "Lilith": "Лилит",
    "Chiron": "Хирон",
    "MC": "Середина неба",
    "Ascendant": "Асцендент",
    "Aries": "Овен",
    "Taurus": "Телец",
    "Gemini": "Близнецы",
    "Cancer": "Рак",
    "Leo": "Лев",
    "Virgo": "Дева",
    "Libra": "Весы",
    "Scorpio": "Скорпион",
    "Sagittarius": "Стрелец",
    "Capricorn": "Козерог",
    "Aquarius": "Водолей",
    "Pisces": "Рыбы",
    "sign": "Знак",
    "house": "Дом",
    "sign_degree": "Градус знака",
    "longitude": "Долгота",
    "retrograde": "Ретроградность",
    "conjunction": "соединение",
    "opposition": "оппозиция",
    "trine": "тригон",
    "square": "квадрат",
    "sextile": "секстиль",
    "quincunx": "квинконс",
    "element": "Стихия",
    "modality": "Модальность",
    "water": "Вода",
    "fire": "Огонь",
    "air": "Воздух",
    "earth": "Земля",
    "cardinal": "Кардинальная",
    "fixed": "Фиксированная",
    "mutable": "Мутабельная",
}


def _decimal(value: float) -> str:
    return f"{value:.6f}".rstrip("0").rstrip(".").replace(".", ",")


def _calculation_rows(snapshot: dict[str, Any]) -> list[str]:
    rows = []
    for fact in snapshot["facts"]:
        if "property" in fact:
            prop, value = fact["property"], fact["value"]
            if prop == "sign":
                label = _NAMES[value]
            elif prop == "retrograde":
                label = "да" if value else "нет"
            elif prop == "house":
                label = str(value)
            else:
                label = _decimal(value) + "°"
            rows.append(f"{_NAMES[fact['body']]} · {_NAMES[prop]}: {label}")
        elif "participants" in fact:
            pair = " и ".join(_NAMES[name] for name in fact["participants"])
            details = [_NAMES[fact["aspect"]]]
            if fact["orb"] is not None:
                details.append(f"орб {_decimal(fact['orb'])}°")
            if fact["applying"] is not None:
                details.append("сходящийся" if fact["applying"] else "расходящийся")
            rows.append(f"{pair} · {', '.join(details)}")
        elif "share" in fact:
            group = fact["group"] if fact["category"] == "house" else _NAMES[fact["group"]]
            members = ", ".join(_NAMES[name] for name in fact["members"])
            rows.append(f"{_NAMES[fact['category']]} · {group}: {_decimal(100 * fact['share'])} % ({members})")
    for limit in snapshot["limitations"]:
        rows.append(
            f"{_NAMES[limit['body']]} · {_NAMES[limit['unavailable']]}: недостаточно данных для точного расчёта"
        )
    return rows


def generate_self_pdf(edition: dict[str, Any]) -> bytes:
    """The reader already checked this publication against its frozen plan and chapter rows."""
    from weasyprint import HTML

    chapters = []
    for section in edition["narrative_payload"]["sections"]:
        paragraphs = "".join(f"<p>{html.escape(p)}</p>" for p in section["body"].split("\n\n") if p.strip())
        chapters.append(f"<section><h2>{html.escape(section['title'])}</h2>{paragraphs}</section>")
    rows = _calculation_rows(edition["deterministic_payload"])
    appendix = "".join(f"<li>{html.escape(row)}</li>" for row in rows)
    document = f"""<!doctype html><html lang="ru"><head><meta charset="utf-8">
    <title>Натальный портрет</title><style>
    @page {{ size: A4; margin: 20mm 21mm 23mm;
      @bottom-right {{ content: 'Астротип · ' counter(page); font: 9pt 'DejaVu Sans'; color: #53617b; }}
    }}
    body {{ margin: 0; font: 11pt/1.6 'DejaVu Sans', sans-serif; color: #172033; overflow-wrap: anywhere; }}
    h1, h2 {{ font-family: 'DejaVu Serif', serif; line-height: 1.24; break-after: avoid; break-inside: avoid; }}
    h1 {{ font-size: 24pt; margin: 0 0 8mm; padding-bottom: 4mm; border-bottom: 1pt solid #ad8444; }}
    h2 {{ font-size: 16pt; margin: 8mm 0 3mm; color: #293d5c; }}
    p {{ margin: 0 0 3mm; orphans: 3; widows: 3; white-space: pre-line; }}
    aside {{ break-before: page; }}
    ul {{ padding: 0; list-style: none; }}
    li {{ break-inside: avoid; padding: 2mm 0; border-bottom: .5pt solid #ddd7cc; }}
    </style></head><body><h1>Натальный портрет</h1>{"".join(chapters)}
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
