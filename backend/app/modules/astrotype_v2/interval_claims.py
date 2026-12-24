"""Atomic Self claims. Only compare values calculated for the same instant."""

from collections import defaultdict
from itertools import combinations
from math import isfinite

from app.chart_engine.aspects import find_aspects
from app.chart_engine.types import PlanetPosition, longitude_to_sign
from app.modules.astrotype_v2.chart_adapter import balance_groups
from app.modules.astrotype_v2.interval_proof import Proof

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


def aggregates(points: list[PlanetPosition]) -> dict[str, object]:
    groups: dict[str, dict[str, list[str]]] = defaultdict(lambda: defaultdict(list))
    for p in points:
        if not isfinite(p.longitude):
            return {}
        sign, _ = longitude_to_sign(p.longitude)
        for category, key in balance_groups(p.name, sign, p.house).items():
            groups[category][key].append(p.name)
    result: dict[str, object] = {}
    for category, items in groups.items():
        population = sorted(name for names in items.values() for name in names)
        result[category + ".population"] = population
        first = min(items, key=lambda key: (-len(items[key]), key))
        for key, members in items.items():
            prefix = f"{category}:{key}"
            share = round(len(members) / len(population), 3)
            result[prefix + ".members"] = sorted(members)
            result[prefix + ".share"] = share
            result[prefix + ".emphasis"] = key == first and share >= 0.5
    return result


def check_dependencies(proofs: dict[str, Proof]) -> dict[str, Proof]:
    """An unchanged number is not evidence if the underlying population changed."""
    result = proofs.copy()
    for key, proof in proofs.items():
        prefix, _, kind = key.rpartition(".")
        if kind in {"orb_degrees", "applying"}:
            required = [prefix + ".aspect"]
        elif kind in {"share", "emphasis"}:
            category = prefix.split(":")[0]
            required = [category + ".population", prefix + ".members"]
            if kind == "emphasis":
                required.extend(k for k in proofs if k.startswith(category + ":") and k.endswith(".members"))
        else:
            continue
        if proof.status == "stable" and any(k not in proofs or proofs[k].status != "stable" for k in required):
            result[key] = Proof("unverified", None, proof.covered, "unstable_source")
    return result
