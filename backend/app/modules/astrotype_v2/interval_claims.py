"""Atomic Self claims. Only compare values calculated for the same instant."""

from itertools import combinations
from math import isfinite

from app.chart_engine.aspects import find_aspects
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


def aspects(points: list[PlanetPosition]) -> dict[str, object]:
    planets = sorted((p for p in points if p.name not in ANGLES and isfinite(p.longitude)), key=lambda p: p.name)
    result: dict[str, object] = {f"{a.name}:{b.name}.aspect": False for a, b in combinations(planets, 2)}
    for aspect in find_aspects(planets):
        pair = f"{aspect.planet_a}:{aspect.planet_b}"
        result[pair + ".aspect"] = aspect.aspect_type
        result[pair + ".orb_degrees"] = aspect.orb
        result[pair + ".applying"] = aspect.is_applying
    return result
