"""Lossless, allowlisted natal context for the Tarot text contract."""

from collections.abc import Mapping
from math import isfinite
from typing import TypedDict


class NatalProjectionError(ValueError):
    """The confirmed chart cannot supply the required groups."""


class Group(TypedDict):
    fields: tuple[str, ...]
    rows: list[list[object]]


class Natal(TypedDict):
    time_accuracy: str
    planets: Group
    houses: Group
    aspects: Group
    balance: Group


_PLANETS = ("name", "sign", "degree", "house", "is_retrograde")
_HOUSES = ("number", "sign", "longitude")
_ASPECTS = ("planet_a", "aspect_type", "planet_b", "orb", "is_applying")
_BALANCE = ("fire", "earth", "air", "water", "cardinal", "fixed", "mutable")


def _rows(chart: Mapping[str, object], key: str) -> list[Mapping[str, object]]:
    rows = chart.get(key)
    if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
        raise NatalProjectionError(f"Invalid natal group: {key}")
    return rows


def _check(key: str, value: object) -> object:
    if key == "house" and value is None:
        return value
    if key in {"house", "number"}:
        valid = type(value) is int and 1 <= value <= 12
    elif key in {"is_retrograde", "is_applying"}:
        valid = isinstance(value, bool)
    elif key in {"degree", "longitude", "orb", *_BALANCE}:
        valid = type(value) is int or (isinstance(value, float) and isfinite(value))
    else:
        valid = isinstance(value, str) and bool(value.strip())
    if not valid:
        raise NatalProjectionError(f"Missing or invalid natal field: {key}")
    return value


def _row(source: Mapping[str, object], fields: tuple[str, ...]) -> list[object]:
    result: list[object] = []
    for key in fields:
        if key not in source:
            raise NatalProjectionError(f"Missing natal field: {key}")
        result.append(_check(key, source[key]))
    return result


def _planet_row(source: Mapping[str, object]) -> list[object]:
    fields = dict(source)
    if "sign_degree" in fields:
        alias = _check("degree", fields["sign_degree"])
        if "degree" in fields and _check("degree", fields["degree"]) != alias:
            raise NatalProjectionError("Conflicting degree and sign_degree")
        fields.setdefault("degree", alias)
    return _row(fields, _PLANETS)


def project_natal(chart: Mapping[str, object], features: Mapping[str, object], time_accuracy: str) -> Natal:
    """Do not mix snapshots, infer absent values, or re-round confirmed numbers."""
    if time_accuracy not in {"exact", "approximate", "unknown"}:
        raise NatalProjectionError("Missing or invalid natal time accuracy")
    planets = [_planet_row(row) for row in _rows(chart, "planets")]
    houses = [_row(row, _HOUSES) for row in _rows(chart, "houses")]
    if not planets or len(houses) != 12 or {row[0] for row in houses} != set(range(1, 13)):
        raise NatalProjectionError("Natal chart must contain planets and twelve unique houses")
    return Natal(
        time_accuracy=time_accuracy,
        planets=Group(fields=_PLANETS, rows=planets),
        houses=Group(fields=_HOUSES, rows=houses),
        aspects=Group(fields=_ASPECTS, rows=[_row(row, _ASPECTS) for row in _rows(chart, "aspects")]),
        balance=Group(fields=_BALANCE, rows=[_row(features, _BALANCE)]),
    )
