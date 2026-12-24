"""Self V3 civil input projected onto the engine's distinct UTC seconds."""

from collections.abc import Iterator
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from app.modules.astrotype_v2.chart_adapter import resolve_birth_utc

SECOND = timedelta(seconds=1)
DAY = timedelta(days=1)


@dataclass(frozen=True, slots=True)
class BirthDomain:
    zone: str
    accuracy: str
    spans: tuple[tuple[datetime, datetime], ...]  # UTC half-open intervals

    def __post_init__(self) -> None:
        previous = None
        if not self.spans:
            raise ValueError("birth_time_clarification_required")
        for start, end in self.spans:
            if (
                any(d.tzinfo is not UTC or d.microsecond for d in (start, end))
                or start >= end
                or (previous and previous > start)
            ):
                raise ValueError("Invalid UTC domain")
            previous = end

    @property
    def size(self) -> int:
        return sum((b - a) // SECOND for a, b in self.spans)

    def __iter__(self) -> Iterator[datetime]:
        for start, end in self.spans:
            while start < end:
                yield start
                start += SECOND


def birth_domain(
    day: date,
    zone: str,
    accuracy: str,
    clock: time | None = None,
    *,
    tolerance: timedelta | None = None,
    bounds: tuple[datetime, datetime] | None = None,
) -> BirthDomain:
    """Explicit approximate bounds are inclusive. Unknown means the whole civil day."""
    try:
        local = ZoneInfo(zone)
    except (ValueError, ZoneInfoNotFoundError) as exc:
        raise ValueError("birth_zone_clarification_required") from exc
    if clock and clock.tzinfo is not None:
        raise ValueError("Expected local wall time")
    if accuracy == "exact" and clock is not None and bounds is None and tolerance is None:
        instant = resolve_birth_utc(day, clock, zone).replace(microsecond=0)
        return BirthDomain(zone, accuracy, ((instant, instant + SECOND),))
    midnight = datetime.combine(day, time.min)
    if accuracy == "unknown" and bounds is None and tolerance is None:
        lo, hi = midnight, midnight + DAY - SECOND
    elif accuracy == "approximate" and bounds is not None and tolerance is None:
        lo, hi = bounds
        if (
            lo.tzinfo
            or hi.tzinfo
            or lo.date() > day
            or hi.date() < day
            or (clock and not lo <= datetime.combine(day, clock) <= hi)
        ):
            raise ValueError("Invalid local bounds")
    elif accuracy == "approximate" and clock is not None and tolerance is not None and bounds is None:
        center = datetime.combine(day, clock)
        lo, hi = center - tolerance, center + tolerance
    else:
        raise ValueError("birth_time_clarification_required")
    if hi <= lo or hi - lo > 2 * DAY:
        raise ValueError("birth_time_clarification_required")
    lo, hi = lo.replace(microsecond=0), hi.replace(microsecond=0)
    # UTC offsets have magnitude <24h. Inverting every UTC second preserves both
    # folds, excludes skipped dates and never assumes a one-hour DST transition.
    cursor = (lo - DAY).replace(tzinfo=UTC)
    end = (hi + DAY).replace(tzinfo=UTC)
    spans = []
    start = None
    while cursor < end:
        wall = cursor.astimezone(local).replace(tzinfo=None)
        if lo <= wall <= hi:
            if start is None:
                start = cursor
        elif start is not None:
            spans.append((start, cursor))
            start = None
        cursor += SECOND
    if start is not None:
        spans.append((start, end))
    return BirthDomain(zone, accuracy, tuple(spans))


def grid(domain: BirthDomain) -> tuple[tuple[datetime, datetime], ...]:
    """Partition each connected component separately; right boundaries are exclusive."""
    step = timedelta(minutes=30)
    cells = []
    for start, end in domain.spans:
        while start < end:
            stop = start + min(step, end - start)
            cells.append((start, stop))
            start = stop
    return tuple(cells)
