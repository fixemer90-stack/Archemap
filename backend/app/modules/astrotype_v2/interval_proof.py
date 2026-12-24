"""Exhaustive proof over the UTC equivalence classes of datetime_to_julian_day.

This method is specific to the engine ignoring microseconds. Never substitute
sparse sampling or use with an engine that evaluates fractional seconds.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from itertools import islice
from math import isfinite
from typing import Literal

from app.modules.astrotype_v2.time_domain import BirthDomain

METHOD = "swiss-all-utc-seconds-v1"


@dataclass(frozen=True, slots=True)
class Proof:
    status: Literal["stable", "variable", "unverified"]
    value: object
    covered: int
    reason: str


def prove(
    domain: BirthDomain, evaluate: Callable[[datetime], Mapping[str, object]], *, budget: int = 345600
) -> dict[str, Proof]:
    """Two different witnesses suffice for variability; stability requires all inputs."""
    first: dict[str, object] = {}
    counts: dict[str, int] = {}
    changed = set()
    total = domain.size
    for instant in islice(domain, budget):
        for key, value in evaluate(instant).items():
            counts.setdefault(key, 0)
            if value is None or (isinstance(value, float) and not isfinite(value)):
                continue
            counts[key] += 1
            previous = first.setdefault(key, value)
            if type(previous) is not type(value) or previous != value:
                changed.add(key)
    results = {}
    for key, count in counts.items():
        if key in changed:
            results[key] = Proof("variable", None, count, "distinct_witnesses")
        elif count != total:
            results[key] = Proof("unverified", None, count, "budget" if budget < total else "coverage_gap")
        else:
            results[key] = Proof("stable", first[key], count, "complete")
    return results
