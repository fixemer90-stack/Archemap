"""Private Self V3 preflight. Never pass a sampled chart or the snapshot to an author."""

from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import datetime
from math import isfinite
from typing import Any

from app.chart_engine import ephemeris
from app.chart_engine.chart import _assign_houses
from app.chart_engine.types import PlanetPosition, longitude_to_sign
from app.modules.astrotype_v2.interval_adaptive import METHOD, adaptive
from app.modules.astrotype_v2.interval_claims import ANGLES, aggregates, aspects, check_dependencies, properties
from app.modules.astrotype_v2.interval_snapshot import ProofContext, pack


@dataclass(frozen=True, slots=True)
class Admission:
    claims: dict[str, object]
    snapshot: dict[str, Any]


def strict_positions(instant: datetime, latitude: float, longitude: float) -> list[PlanetPosition]:
    # The legacy compute_* helpers can fall back to sample data. Do not use them here.
    planets, houses, angles = ephemeris.strict_chart_inputs(instant, latitude, longitude)
    if angles is None or len(houses) != 12 or not all(isfinite(x) for x, _ in houses):
        return planets
    points = _assign_houses(planets, houses)
    for key, value in zip(("Ascendant", "MC"), angles, strict=True):
        if isfinite(value):
            sign, degree = longitude_to_sign(value)
            points.append(PlanetPosition(key, value, 0, 0, sign, degree))
    return points


# Empirical envelopes are for offline comparison only, not publication.
_VALIDATED_ENGINES: frozenset[str] = frozenset()


def admit(
    context: ProofContext,
    latitude: float,
    longitude: float,
    accepts_core: Callable[[dict[str, object]], bool],
    budget: int,
) -> Admission:
    ephemeris.strict_engine_version()
    if not (-90 <= latitude <= 90 and -180 <= longitude <= 180) or (latitude == 0 and longitude == 0):
        raise ValueError("birth_place_clarification_required")
    if context.method != METHOD:
        raise ValueError("birth_time_coverage_incomplete")
    ephemeris.init_ephemeris()
    expected = set(ephemeris.PLANET_NAMES)

    def evaluate(t: datetime) -> dict[str, object]:
        points = strict_positions(t, latitude, longitude)
        claims = properties(points)
        claims.update({p.name + ".speed": p.speed for p in points if p.name not in ANGLES})
        claims.update(aspects(points))
        bodies = {p.name for p in points if p.name not in ANGLES}
        for missing in expected - bodies:
            claims[missing + ".sign"] = None
        # A failed ephemeris lookup cannot silently shrink an aggregate's denominator.
        if bodies == expected:
            claims.update(aggregates(points))
        else:
            for category in ("element", "modality", "house"):
                claims[category + ".population"] = None
        return claims

    envelopes = ephemeris.strict_engine_version() in _VALIDATED_ENGINES
    if envelopes:
        context = replace(context, method=METHOD + ":experimental")
    proofs = check_dependencies(adaptive(context.domain, evaluate, budget=budget, envelopes=envelopes))
    allowed = {}
    for key, proof in proofs.items():
        if proof.status != "stable" or key.endswith((".members", ".population")):
            continue
        if proof.value is False and key.endswith((".aspect", ".emphasis")):
            continue
        allowed[key] = proof.value
    if not allowed or not accepts_core(allowed.copy()):
        raise ValueError("birth_time_insufficient_core")
    return Admission(allowed, pack(context, proofs))
