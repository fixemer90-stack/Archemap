"""Offline synthetic Self benchmark: python -m scripts.benchmark_e29 (slow reference)."""

import json
from datetime import date, datetime, time, timedelta
from statistics import median
from time import perf_counter
from unittest.mock import patch
from uuid import UUID

from app.chart_engine import ephemeris
from app.modules.astrotype_v2 import interval_admission as admission
from app.modules.astrotype_v2.interval_claims import ANGLES, aggregates, aspects, check_dependencies, properties
from app.modules.astrotype_v2.interval_proof import Proof, prove
from app.modules.astrotype_v2.time_domain import birth_domain
from workers.tasks.astrotype_v2 import _RevisionChartInput, prepare_self_v3_evidence


def differences(actual: dict[str, Proof], reference: dict[str, Proof]) -> dict[str, str]:
    diff = {}
    for key in sorted(actual.keys() | reference.keys()):
        a, r = actual.get(key), reference.get(key)
        if (
            a
            and a.status == "stable"
            and (not r or r.status != "stable" or a.covered != r.covered or json.dumps(a.value) != json.dumps(r.value))
        ):
            raise ValueError(f"false stability: {key}")
        left = a.status if a else "missing"
        right = r.status if r else "missing"
        if left != right:
            diff[key] = f"{left} → {right}"
    return diff


def baseline(t: datetime) -> dict[str, object]:
    p = admission.strict_positions(t, 52.0, 12.0)
    row = properties(p) | aspects(p)
    missing = set(ephemeris.PLANET_NAMES) - {x.name for x in p if x.name not in ANGLES}
    if not missing:
        return row | aggregates(p)
    return (
        row
        | {name + ".sign": None for name in missing}
        | {k + ".population": None for k in ("element", "house", "modality")}
    )


def run(day: date, zone: str, clock: time | None, reference: dict[str, Proof] | None = None) -> None:
    accuracy = "unknown" if clock is None else "approximate"
    tolerance = timedelta(seconds=30) if clock else None
    profile = _RevisionChartInput(UUID(int=1), day, clock, accuracy, "synthetic", 52.0, 12.0, zone)
    times = []
    calls = []
    previous = None
    for _ in range(7 if clock is None else 1):
        with (
            patch.object(admission, "_VALIDATED_ENGINES", frozenset({"2.10.03"})),
            patch.object(admission, "strict_positions", wraps=admission.strict_positions) as calc,
        ):
            start = perf_counter()
            result = prepare_self_v3_evidence(
                profile, zone_version="benchmark", tolerance=tolerance, accepts_core=lambda c: "Mercury.sign" in c
            )
            times.append(round(perf_counter() - start, 6))
            calls.append(calc.call_count)
        if previous is not None and previous != result.snapshot:
            raise ValueError("inconsistent repeats")
        previous = result.snapshot
    actual = {k: Proof(**v) for k, v in result.snapshot["proofs"].items()}
    print(day, zone, ephemeris.strict_engine_version(), times, median(times), calls, len(result.claims), flush=True)
    if reference is None:
        domain = birth_domain(day, zone, accuracy, clock, tolerance=tolerance)
        reference = check_dependencies(prove(domain, baseline))
    print(
        len(actual), len(reference), sum(p.status == "stable" for p in actual.values()), differences(actual, reference)
    )
    if clock is None and median(times) > 2:
        raise ValueError("timing target missed")


if __name__ == "__main__":
    run(date(2024, 11, 3), "America/New_York", time(1, 30))
    run(date(2024, 3, 20), "UTC", time(3, 6, 24))
    run(date(2000, 1, 1), "UTC", None)
