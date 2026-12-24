"""Adapter from chart-engine output to Astrotype v2 normalized ORM rows."""

from __future__ import annotations

import uuid
from collections import Counter
from dataclasses import dataclass
from datetime import UTC, date, datetime, time
from typing import Any
from zoneinfo import ZoneInfo

from app.chart_engine.features import SIGN_ELEMENTS, SIGN_MODALITIES
from app.chart_engine.types import ChartData
from app.modules.astrotype_v2 import models
from app.modules.astrotype_v2.reference_data import canonicalize_body_pair

_BALANCE_BODIES_EXCLUDED = frozenset({"Ascendant", "MC"})


@dataclass(frozen=True, slots=True)
class NatalTimingProvenance:
    """Source timing metadata used to build a canonical fail-closed proof."""

    birth_time_accuracy: str
    birth_time: time | None

    def require_self_v3_time(self) -> time:
        """Without an interval solver no single sample can establish stability."""
        if self.birth_time_accuracy != "exact" or self.birth_time is None:
            raise ValueError("birth_time_clarification_required")
        return self.birth_time

    def as_payload(self) -> dict[str, object]:
        has_user_time = self.birth_time is not None and self.birth_time_accuracy in {"exact", "approximate"}
        return {
            "contract_version": "natal-timing-proof-v1",
            "birth_time_confidence": self.birth_time_accuracy,
            "user_supplied_time": has_user_time,
            "synthetic_noon": not has_user_time,
        }


@dataclass(frozen=True, slots=True)
class NatalChartRows:
    """V2 ORM row bundle built from one chart-engine result, before persistence."""

    chart: models.NatalChart
    planet_positions: list[models.NatalPlanetPosition]
    houses: list[models.NatalHouse]
    aspects: list[models.NatalAspect]
    balances: list[models.NatalChartBalance]
    patterns: list[models.NatalChartPattern]


def build_natal_chart_rows(
    *,
    chart_data: ChartData,
    user_id: uuid.UUID,
    profile_id: uuid.UUID,
    engine_version: str,
    input_hash: str,
    timing_provenance: NatalTimingProvenance,
) -> NatalChartRows:
    """Convert chart-engine data into v2 natal-only ORM rows without persisting them."""
    chart_id = uuid.uuid4()
    chart = models.NatalChart(
        id=chart_id,
        user_id=user_id,
        profile_id=profile_id,
        engine_version=engine_version,
        input_hash=input_hash,
        birth_datetime_utc=chart_data.birth_datetime,
        timezone=chart_data.timezone,
        latitude=chart_data.latitude,
        longitude=chart_data.longitude,
        house_system=chart_data.house_system,
        calculation_payload={
            "ayanamsa": chart_data.ayanamsa,
            "birth_time_proof": timing_provenance.as_payload(),
        },
    )

    planet_positions = [
        models.NatalPlanetPosition(
            chart_id=chart_id,
            body=planet.name,
            longitude=planet.longitude,
            latitude=planet.latitude,
            speed=planet.speed,
            sign=planet.sign,
            sign_degree=planet.sign_degree,
            house_number=planet.house,
            retrograde=planet.is_retrograde,
        )
        for planet in chart_data.planets
    ]

    houses = [
        models.NatalHouse(
            chart_id=chart_id,
            house_number=house.number,
            longitude=house.longitude,
            sign=house.sign,
        )
        for house in chart_data.houses
    ]

    aspects = [
        models.NatalAspect(
            chart_id=chart_id,
            body_a=body_a,
            body_b=body_b,
            aspect_code=aspect.aspect_type,
            angle_degrees=aspect.angle,
            orb_degrees=aspect.orb,
            applying=aspect.is_applying,
            strength=_aspect_strength(aspect.orb),
        )
        for aspect in chart_data.aspects
        for body_a, body_b in [canonicalize_body_pair(aspect.planet_a, aspect.planet_b)]
    ]

    balances = _build_balance_rows(chart_id, chart_data)
    patterns = _build_pattern_rows(chart_id, balances)

    return NatalChartRows(
        chart=chart,
        planet_positions=planet_positions,
        houses=houses,
        aspects=aspects,
        balances=balances,
        patterns=patterns,
    )


def _aspect_strength(orb_degrees: float) -> float:
    """Return a simple deterministic strength score in [0, 1]."""
    return round(max(0.0, min(1.0, 1.0 - abs(orb_degrees) / 12.0)), 3)


def balance_groups(body: str, sign: str, house: int | None) -> dict[str, str]:
    """Use identical population rules for aggregate values and their evidence."""
    if body in _BALANCE_BODIES_EXCLUDED:
        return {}
    groups = {"element": SIGN_ELEMENTS.get(sign, "unknown"), "modality": SIGN_MODALITIES.get(sign, "unknown")}
    if house is not None:
        groups["house"] = str(house)
    return groups


def _build_balance_rows(chart_id: uuid.UUID, chart_data: ChartData) -> list[models.NatalChartBalance]:
    counts: dict[str, Counter[str]] = {key: Counter() for key in ("element", "modality", "house")}
    for planet in chart_data.planets:
        for category, key in balance_groups(planet.name, planet.sign, planet.house).items():
            counts[category][key] += 1
    return [
        row for category, counter in counts.items() for row in _counter_to_balance_rows(chart_id, category, counter)
    ]


def _counter_to_balance_rows(
    chart_id: uuid.UUID,
    category: str,
    counter: Counter[Any],
) -> list[models.NatalChartBalance]:
    total = sum(counter.values()) or 1
    sorted_items = sorted(counter.items(), key=lambda item: (-item[1], str(item[0])))
    return [
        models.NatalChartBalance(
            chart_id=chart_id,
            category=category,
            key=str(key),
            value=round(count / total, 3),
            rank=index + 1,
        )
        for index, (key, count) in enumerate(sorted_items)
        if key != "unknown"
    ]


def _build_pattern_rows(
    chart_id: uuid.UUID,
    balances: list[models.NatalChartBalance],
) -> list[models.NatalChartPattern]:
    rows: list[models.NatalChartPattern] = []
    for balance in balances:
        if balance.rank == 1 and balance.value >= 0.5:
            rows.append(
                models.NatalChartPattern(
                    chart_id=chart_id,
                    pattern_code=f"emphasis_{balance.category}_{balance.key}",
                    label=f"{balance.category} emphasis: {balance.key}",
                    weight=balance.value,
                    evidence={"category": balance.category, "key": balance.key, "value": balance.value},
                )
            )
    return rows


def resolve_birth_utc(day: date, clock: time, timezone_name: str) -> datetime:
    """Resolve a wall clock only when the zone identifies exactly one instant.

    Stored profile times do not carry a confirmed fold. Try both offsets and
    discard any candidate that maps back to a different local clock.
    """
    zone = ZoneInfo(timezone_name)
    local = datetime.combine(day, clock, tzinfo=None)
    candidates = set()
    for fold in (0, 1):
        instant = local.replace(tzinfo=zone, fold=fold).astimezone(UTC)
        if instant.astimezone(zone).replace(tzinfo=None) == local:
            candidates.add(instant)
    if not candidates:
        raise ValueError("Birth time is nonexistent in the selected timezone")
    if len(candidates) != 1:
        raise ValueError("Birth time is ambiguous in the selected timezone")
    return candidates.pop()
