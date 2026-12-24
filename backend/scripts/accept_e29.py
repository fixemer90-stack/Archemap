"""Offline E29 acceptance. Run as python -m scripts.accept_e29 in backend."""

from concurrent.futures import ProcessPoolExecutor
from datetime import date, timedelta
from statistics import median
from time import perf_counter
from uuid import UUID

from app.chart_engine import ephemeris
from app.modules.astrotype_v2.interval_adaptive import LIMIT, METHOD
from app.modules.astrotype_v2.interval_admission import strict_positions
from app.modules.astrotype_v2.interval_claims import aspects, check_dependencies, properties
from app.modules.astrotype_v2.interval_proof import Proof, prove
from app.modules.astrotype_v2.time_domain import birth_domain
from scripts.benchmark_e29 import baseline, differences
from workers.tasks.astrotype_v2 import _RevisionChartInput, prepare_self_v3_evidence

Case = tuple[date, str, float, float]
controls = (
    (date(2000, 1, 1), "UTC"),
    (date(2024, 1, 17), "UTC"),
    (date(2024, 3, 20), "UTC"),
    (date(2024, 11, 3), "America/New_York"),
    (date(1901, 6, 21), "Europe/Paris"),
)


def corpus() -> list[Case]:
    zones = ("UTC", "Asia/Tokyo", "America/New_York", "Australia/Sydney", "Europe/Paris")
    return [
        (
            date(1800 + i * 300 // 99, 1 + i * 5 % 12, 1 + i * 11 % 28),
            zones[i % 5],
            float(i * 37 % 129 - 64),
            float(i * 71 % 359 - 179),
        )
        for i in range(100)
    ]


def check_recall(n: int, total: int) -> None:
    if total <= 0 or n * 100 < 95 * total:
        raise ValueError("insufficient recall")


def calculate(case: Case) -> dict[str, Proof]:
    day, zone, lat, lon = case
    profile = _RevisionChartInput(UUID(int=1), day, None, "unknown", "synthetic", lat, lon, zone)
    result = prepare_self_v3_evidence(
        profile, zone_version="acceptance", accepts_core=lambda c: any(k.endswith(".sign") for k in c)
    )
    proofs = {k: Proof(**v) for k, v in result.snapshot["proofs"].items()}
    expected = {
        k: p.value
        for k, p in proofs.items()
        if p.status == "stable"
        and not k.endswith((".members", ".population"))
        and not (p.value is False and k.endswith((".aspect", ".emphasis")))
    }
    if not expected or result.claims != expected or check_dependencies(proofs) != proofs:
        raise ValueError(f"admission mismatch {day}")
    return proofs


def smoke(case: Case) -> int:
    day, zone, lat, lon = case
    proofs = calculate(case)
    domain = birth_domain(day, zone, "unknown")
    stable = {k: p for k, p in proofs.items() if p.status == "stable"}
    if not stable or any(p.covered != domain.size for p in stable.values()):
        raise ValueError(f"incomplete coverage {day}")
    for a, b in domain.spans:
        for t in (a + (b - a) // 7, a + (b - a) * 5 // 7, b - timedelta(seconds=1)):
            points = strict_positions(t.replace(microsecond=0), lat, lon)
            row = properties(points) | aspects(points)
            for k, p in stable.items():
                if k.startswith(("element:", "modality:", "house:", "element.", "modality.", "house.")):
                    continue
                if row.get(k) != p.value or type(row.get(k)) is not type(p.value):
                    raise ValueError(f"contradiction {day} {k}")
    return len(stable)


def compare(entry: tuple[date, str]) -> tuple[int, int]:
    day, zone = entry
    actual = calculate((day, zone, 52.0, 12.0))
    domain = birth_domain(day, zone, "unknown")
    ref = check_dependencies(prove(domain, baseline))
    diff = differences(actual, ref)
    kept = sum(p.status == "stable" for p in actual.values())
    total = sum(p.status == "stable" for p in ref.values())
    print(day, zone, domain.size, kept, total, diff, flush=True)
    return kept, total


def main() -> None:
    print(ephemeris.strict_engine_version(), METHOD, LIMIT, flush=True)
    if (
        ephemeris.strict_engine_version() != "2.10.03"
        or len(set(corpus())) != 100
        or set(controls) & {(d, z) for d, z, _, _ in corpus()}
    ):
        raise ValueError("invalid protocol")
    times = []
    for _ in range(7):
        start = perf_counter()
        calculate((date(2000, 1, 1), "UTC", 52.0, 12.0))
        times.append(round(perf_counter() - start, 6))
    print("timing", times, median(times), flush=True)
    if median(times) > 2:
        raise ValueError("slow calculation")
    with ProcessPoolExecutor(max_workers=7) as pool:
        refs = [pool.submit(compare, item) for item in controls]
        results = list(pool.map(smoke, corpus()))
        print("corpus", len(results), min(results), max(results), flush=True)
        for case in [
            (date(2024, 3, 10), "America/New_York", 40.0, -74.0),
            (date(2024, 6, 21), "UTC", 80.0, 10.0),
            (date(2024, 12, 21), "UTC", -80.0, 10.0),
        ]:
            print("edge", case, smoke(case), flush=True)
        scores = [f.result() for f in refs]
    kept = sum(x for x, _ in scores)
    total = sum(y for _, y in scores)
    check_recall(kept, total)
    print("recall", kept, total, kept / total, flush=True)


if __name__ == "__main__":
    main()
