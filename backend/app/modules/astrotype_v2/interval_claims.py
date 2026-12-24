"""Atomic Self claims. Only compare values calculated for the same instant."""

from math import isfinite

from app.chart_engine.types import PlanetPosition, longitude_to_sign

ANGLES = {"Ascendant", "MC"}


def properties(points: list[PlanetPosition]) -> dict[str, object]:
    result: dict[str, object] = {}
    for p in points:
        if not isfinite(p.longitude):
            continue
        sign, degree = longitude_to_sign(p.longitude)
        result[p.name + ".sign"] = sign
        result[p.name + ".longitude"] = p.longitude % 360
        result[p.name + ".sign_degree"] = degree
        if p.name not in ANGLES:
            result[p.name + ".house"] = p.house if p.house is not None and 1 <= p.house <= 12 else None
            result[p.name + ".retrograde"] = p.is_retrograde if isfinite(p.speed) else None
    return result
