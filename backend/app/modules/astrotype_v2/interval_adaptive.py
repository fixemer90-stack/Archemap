"""Bounded subdivision for Swiss geocentric claims. See E29/TIME-UNCERTAINTY.md."""

from collections import deque
from collections.abc import Callable
from datetime import datetime
from math import isfinite

from app.chart_engine.ephemeris import ASPECT_ANGLES, DEFAULT_ORBS
from app.modules.astrotype_v2.interval_proof import Proof
from app.modules.astrotype_v2.time_domain import SECOND, BirthDomain, grid

METHOD = "swiss-grid-1800-moshier-v3"
LIMIT = 192
# Outward envelopes (deg/day, deg/day²), not endpoint derivatives.
# TNODE and MAPOGEE only; not mean node, osculating apogee, Chiron or angles.
MOTION = {
    "Sun": (2.0, 0.01),
    "Moon": (32.0, 2.0),
    "Mercury": (5.0, 0.5),
    "Venus": (3.0, 0.1),
    "Mars": (2.0, 0.05),
    "Jupiter": (0.6, 0.01),
    "Saturn": (0.3, 0.005),
    "Uranus": (0.2, 0.003),
    "Neptune": (0.1, 0.002),
    "Pluto": (0.1, 0.002),
    "North Node": (0.6, 0.2),
    "Lilith": (0.3, 0.001),
}
Row = dict[str, object]


def _bounds(row: Row, seconds: int) -> set[str]:
    """Certify strict separation from every relevant boundary over a half-open cell."""
    days = (seconds - 1) / 86400
    safe = set()
    radii: dict[str, float] = {}
    drift: dict[str, float] = {}
    positions: dict[str, float] = {}
    speeds: dict[str, float] = {}
    for name, (rate, accel) in MOTION.items():
        x = row.get(name + ".longitude")
        v = row.get(name + ".speed")
        if not isinstance(x, (int, float)) or not isfinite(x):
            continue
        if not isinstance(v, (int, float)) or not isfinite(v) or abs(v) > rate:
            continue
        positions[name] = x
        radii[name] = rate * days + 0.004
        if min(x % 30, 30 - x % 30) > radii[name]:
            safe.add(name + ".sign")
        speeds[name] = v
        drift[name] = accel * days + 0.001
        if abs(v) > drift[name]:
            safe.add(name + ".retrograde")
    for key in row:
        if not key.endswith(".aspect"):
            continue
        pair = key.removesuffix(".aspect")
        a, b = pair.split(":")
        if a not in positions or b not in positions:
            continue
        delta = positions[a] - positions[b]
        distance = abs((delta + 180) % 360 - 180)
        radius = radii[a] + radii[b]
        # Shortest distance and absolute orb are both 1-Lipschitz.
        if any(abs(abs(distance - angle) - DEFAULT_ORBS[k]) <= radius for k, angle in ASPECT_ANGLES.items()):
            continue
        safe.add(key)
        kind = row[key]
        if isinstance(kind, str) and a in speeds and b in speeds:
            future = abs((delta + speeds[a] - speeds[b] + 180) % 360 - 180)
            angle = ASPECT_ANGLES[kind]
            error = drift[a] + drift[b]
            # On one affine branch of the folded orb, the same longitude
            # error cancels from both terms. Never cross 0, 180 or exactness.
            shift = abs(speeds[a] - speeds[b])
            clearance = min(distance, 180 - distance, abs(distance - angle))
            same_branch = clearance > radius + shift + error and shift > error + 1e-10
            if same_branch or abs(abs(distance - angle) - abs(future - angle)) > 2 * radius + error:
                safe.add(pair + ".applying")
    for category in ("element", "modality"):
        members = row.get(category + ".population")
        if isinstance(members, list) and members and all(n + ".sign" in safe for n in members):
            safe.update(k for k in row if k.startswith((category + ":", category + ".")))
    return safe


def adaptive(
    domain: BirthDomain, evaluate: Callable[[datetime], Row], *, budget: int = LIMIT, envelopes: bool = False
) -> dict[str, Proof]:
    cells = grid(domain)
    cache: dict[datetime, Row] = {}
    first: Row = {}
    changed: set[str] = set()
    keys: set[str] = set()
    missing: set[str] = set()
    total = domain.size
    limit = min(budget, LIMIT)
    witnesses = 0

    def sample(t: datetime, *, witness: bool = True) -> None:
        nonlocal witnesses
        if t in cache:
            return
        row = evaluate(t)
        cache[t] = row
        if not witness:
            return
        valid = {
            k
            for k, v in row.items()
            if not k.endswith(".speed") and v is not None and not (isinstance(v, float) and not isfinite(v))
        }
        missing.update(keys - valid)
        if witnesses:
            missing.update(valid - keys)
        witnesses += 1
        keys.update(k for k in row if not k.endswith(".speed"))
        missing.update(keys - valid)
        for k in valid:
            value = row[k]
            prev = first.setdefault(k, value)
            if type(prev) is not type(value) or prev != value:
                changed.add(k)

    if len(cells) > limit:
        raise ValueError("birth_time_coverage_incomplete")
    for start, _ in cells:
        sample(start)
    for start, end in domain.spans:
        if total > limit and end - start > SECOND and len(cache) < limit:
            sample(end, witness=False)
    queue = deque(cells)
    covered: dict[str, int] = {}
    while queue:
        start, end = queue.popleft()
        size = (end - start) // SECOND
        candidates = first.keys() - changed - missing
        safe = set(candidates) if size == 1 else set()
        if size > 1 and envelopes and start.year >= 1800 and end.year <= 2100:
            safe = _bounds(cache[start], size) & candidates
        unresolved = candidates - safe
        # No interpolation of degrees, houses or unsupported ephemeris bodies.
        # For small windows exact leaves can still resolve these independently.
        refine = any(
            (k.endswith((".sign", ".retrograde")) and k.split(".")[0] in MOTION)
            or (k.endswith((".aspect", ".applying")) and set(k.split(".")[0].split(":")) <= MOTION.keys())
            for k in unresolved
        )
        if (
            unresolved
            and len(cache) < limit
            and (total <= limit or (envelopes and refine and start.year >= 1800 and end.year <= 2100))
        ):
            mid = start + (size // 2) * SECOND
            sample(mid)
            queue.extend(((start, mid), (mid, end)))
            continue
        for k in candidates:
            covered[k] = covered.get(k, 0) + (size if k in safe else 1)
    result = {}
    for k in sorted(keys):
        count = covered.get(k, 0)
        if k in changed:
            result[k] = Proof("variable", None, max(2, count), "distinct_witnesses")
        elif k in missing or count != total:
            reason = "coverage_gap" if k in missing else "budget" if len(cache) >= limit else "unsupported_bound"
            result[k] = Proof("unverified", None, count, reason)
        else:
            result[k] = Proof("stable", first[k], count, "complete")
    return result
