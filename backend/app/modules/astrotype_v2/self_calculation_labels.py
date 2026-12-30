"""Shared Russian labels for public chart notes and calculation appendices."""

# ruff: noqa: RUF001
from typing import Any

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


def calculation_rows(snapshot: dict[str, Any]) -> list[str]:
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


def expert_labels(value: object) -> object:
    """Localize chart values in the outgoing copy only, not IDs, keys or measurements."""
    if isinstance(value, dict):
        return {key: expert_labels(v) for key, v in value.items()}
    if isinstance(value, (tuple, list)):
        return [expert_labels(v) for v in value]
    return _NAMES.get(value, value) if isinstance(value, str) else value


# Exact word forms, not stem matching: e.g. «девушка» is not Virgo.
_FORMS = {
    "Sun": "Солнца Солнцу Солнцем",
    "Moon": "Луны Луне Луну Луной",
    "Mercury": "Меркурия Меркурию Меркурием Меркурии",
    "Venus": "Венеры Венере Венеру Венерой",
    "Aries": "Овне Овна",
    "Taurus": "Тельце Тельца",
    "Gemini": "Близнецах Близнецов",
    "Cancer": "Раке Рака",
    "Leo": "Льве Льва",
    "Virgo": "Деве Девы",
    "Libra": "Весах Весов",
    "Scorpio": "Скорпионе Скорпиона",
    "Sagittarius": "Стрельце Стрельца",
    "Capricorn": "Козероге Козерога",
    "Aquarius": "Водолее Водолея",
    "Pisces": "Рыбах Рыб",
    "North Node": "",
    "Lilith": "",
    "conjunction": "соединении соединения",
    "opposition": "оппозиции оппозицию",
    "square": "квадрате квадрата",
    "trine": "тригоне тригона",
    "sextile": "секстиле секстиля",
    "quincunx": "квинконсе квинконса",
}
for _key in ("Mars", "Jupiter", "Saturn", "Uranus", "Neptune", "Pluto", "Chiron", "Ascendant"):
    _FORMS[_key] = " ".join(_NAMES[_key] + ending for ending in ("а", "у", "ом", "е"))


def same_chart_term(original: str, replacement: str) -> bool:
    key = original.lower() if original.lower() in _FORMS else original.title()
    return key in _FORMS and replacement in (_NAMES[key], *_FORMS[key].split())
