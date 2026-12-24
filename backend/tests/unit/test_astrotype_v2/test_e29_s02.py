"""E29 Self: verify local birth time at the engine boundary."""

from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest

from app.chart_engine.types import ChartData, PlanetPosition
from app.modules.astrotype_v2 import models
from app.modules.astrotype_v2.chart_adapter import NatalTimingProvenance, build_natal_chart_rows
from app.modules.astrotype_v2.fact_extractor import build_aspect_fact_rows, build_placement_fact_rows
from app.modules.astrotype_v2.time_domain import BirthDomain
from workers.tasks import astrotype_v2 as worker


class EngineReachedError(Exception):
    """Stop before calculating or writing chart rows."""


def _profile(day: date, clock: time, zone: str) -> worker._RevisionChartInput:
    return worker._RevisionChartInput(
        id=UUID(int=29),
        birth_date=day,
        birth_time=clock,
        birth_time_accuracy="exact",
        birth_place="Test",
        latitude=35.0,
        longitude=139.0,
        timezone=zone,
    )


async def _check_engine_time(
    monkeypatch: pytest.MonkeyPatch, profile: worker._RevisionChartInput, expected: datetime
) -> None:
    repository = AsyncMock()
    repository.get_chart_by_profile_engine_input.return_value = None
    engine = Mock(side_effect=EngineReachedError)
    monkeypatch.setattr(worker, "build_chart", engine)
    before = (profile.birth_date, profile.birth_time, profile.timezone)
    with pytest.raises(EngineReachedError):
        await worker._get_or_create_chart(repository=repository, profile=profile, user_id=UUID(int=30))
    engine.assert_called_once_with(
        birth_datetime=expected, latitude=profile.latitude, longitude=profile.longitude, timezone_name=profile.timezone
    )
    assert engine.call_args.kwargs["birth_datetime"].tzinfo is UTC
    assert (profile.birth_date, profile.birth_time, profile.timezone) == before


async def test_e29_02_01_local_midnight_previous_utc_year(monkeypatch: pytest.MonkeyPatch) -> None:
    await _check_engine_time(
        monkeypatch, _profile(date(2001, 1, 1), time(0), "Asia/Tokyo"), datetime(2000, 12, 31, 15, tzinfo=UTC)
    )


@pytest.mark.parametrize(
    ("zone", "day", "clock", "reason"),
    [
        ("America/New_York", date(2024, 3, 10), time(2, 30), "nonexistent"),
        ("America/New_York", date(2024, 11, 3), time(1, 30), "ambiguous"),
        ("Australia/Lord_Howe", date(2024, 10, 6), time(2, 15), "nonexistent"),
    ],
)
async def test_e29_02_02_unresolved_clock_stops_before_cache(
    monkeypatch: pytest.MonkeyPatch, zone: str, day: date, clock: time, reason: str
) -> None:
    profile = _profile(day, clock, zone)
    engine = Mock(side_effect=EngineReachedError)
    monkeypatch.setattr(worker, "build_chart", engine)
    repository = AsyncMock()
    repository.get_chart_by_profile_engine_input.return_value = None
    with pytest.raises(ValueError, match=reason):
        await worker._get_or_create_chart(repository=repository, profile=profile, user_id=UUID(int=30))
    engine.assert_not_called()
    repository.get_chart_by_profile_engine_input.assert_not_awaited()


async def test_e29_02_02_after_fold_is_unambiguous(monkeypatch: pytest.MonkeyPatch) -> None:
    await _check_engine_time(
        monkeypatch,
        _profile(date(2024, 11, 3), time(2, 30), "America/New_York"),
        datetime(2024, 11, 3, 7, 30, tzinfo=UTC),
    )


def test_e29_02_03_placement_distinguishes_zero_false_null_and_missing() -> None:
    chart = UUID(int=29)
    position = models.NatalPlanetPosition(
        id=UUID(int=31), chart_id=chart, body="Mercury", sign="Aries", sign_degree=0.0, house_number=None
    )

    def extract() -> dict[str, object]:
        facts, links = build_placement_fact_rows(chart_id=chart, positions=[position])
        assert links[0].source_id == position.id and links[0].fact_id == facts[0].id
        assert facts[0].payload["house_number"] is None
        assert facts[0].payload["sign_degree"] == 0.0
        return facts[0].payload

    missing = extract()
    position.retrograde = False
    position.longitude = 0.0
    direct = extract()
    assert direct["retrograde"] is False and direct["longitude"] == 0.0
    assert "missing_reasons" not in direct
    null_row = models.NatalPlanetPosition(
        id=position.id,
        chart_id=chart,
        body="Mercury",
        sign="Aries",
        sign_degree=0.0,
        house_number=None,
        longitude=None,
        retrograde=None,
    )
    position = null_row
    unknown = extract()
    assert missing["missing_reasons"] == {"retrograde": "absent", "longitude": "absent"}
    assert unknown["missing_reasons"] == {"retrograde": "null", "longitude": "null"}
    assert unknown["retrograde"] is None and missing["longitude"] is None


async def test_e29_02_04_aspect_keeps_source_and_unrounded_degrees() -> None:
    chart = UUID(int=29)
    aspect = models.NatalAspect(
        id=UUID(int=32),
        chart_id=chart,
        body_a="Saturn",
        body_b="Mercury",
        aspect_code="sextile",
        angle_degrees=60.0,
        orb_degrees=1.23456789,
        applying=False,
        strength=0.8,
    )
    repo = AsyncMock()
    repo.get_aspect_pair_interpretation.return_value = None
    (fact,), (link,) = await build_aspect_fact_rows(repo, chart_id=chart, aspects=[aspect])
    assert (fact.payload["body_a"], fact.payload["body_b"]) == ("Mercury", "Saturn")
    assert fact.payload["aspect_code"] == "sextile"
    assert fact.payload["orb_degrees"] == aspect.orb_degrees
    assert fact.payload["angle_degrees"] == 60.0
    assert fact.payload["applying"] is False
    assert link.source_id == aspect.id and link.fact_id == fact.id
    assert link.source_table == models.NatalAspect.__tablename__


async def test_e29_02_05_overlapping_aggregates_keep_distinct_inputs() -> None:
    rows = build_natal_chart_rows(
        chart_data=ChartData(
            datetime(2000, 1, 1, tzinfo=UTC),
            1,
            1,
            "UTC",
            planets=[
                PlanetPosition("Mercury", 0, 0, 1, "Aries", 0, 1),
                PlanetPosition("Sun", 120, 0, 1, "Leo", 0, 2),
                PlanetPosition("Moon", 90, 0, 1, "Cancer", 0, 1),
                PlanetPosition("Ascendant", 0, 0, 1, "Aries", 0, 1),
            ],
        ),
        user_id=UUID(int=1),
        profile_id=UUID(int=2),
        engine_version="test",
        input_hash="offline",
        timing_provenance=NatalTimingProvenance("exact", time(0)),
    )
    facts, _ = await worker._create_fact_rows(
        repository=AsyncMock(),
        chart_id=rows.chart.id,
        positions=rows.planet_positions,
        aspects=[],
        balances=rows.balances,
        patterns=rows.patterns,
    )
    payload = {f.fact_key: f.payload for f in facts}
    placements = {f.payload["body"]: f.fact_key for f in facts if f.fact_type == "placement"}
    for key, members in [
        ("element:fire", ["Mercury", "Sun"]),
        ("house:1", ["Mercury", "Moon"]),
        ("modality:cardinal", ["Mercury", "Moon"]),
    ]:
        balance = "balance:" + key
        lineage = payload[balance]["lineage"]
        assert lineage == {
            "rule": "share_v1",
            "members": sorted(placements[x] for x in members),
            "population": sorted(placements[x] for x in ("Sun", "Mercury", "Moon")),
        }
        pattern = payload["pattern:emphasis_" + key.replace(":", "_")]
        assert pattern["lineage"] == {
            "rule": "rank_one_at_least_half_v1",
            "balance": balance,
            "members": lineage["members"],
        }


@pytest.mark.parametrize(
    ("accuracy", "clock"), [("unknown", None), ("unknown", time(12)), ("approximate", time(1)), ("exact", None)]
)
async def test_e29_02_06_no_interval_proof_requires_clarification(
    monkeypatch: pytest.MonkeyPatch, accuracy: str, clock: time | None
) -> None:
    profile = replace(_profile(date(2001, 1, 1), time(0), "UTC"), birth_time=clock, birth_time_accuracy=accuracy)

    # Both ends are Aries; the middle crosses back into Pisces. No interval solver exists.
    def crossing(*, birth_datetime: datetime, **kwargs: object) -> ChartData:
        longitude = 359.99 if birth_datetime.hour == 12 else 0.01
        raise AssertionError(f"Unproven sample at {longitude}")

    engine = Mock(side_effect=crossing)
    monkeypatch.setattr(worker, "build_chart", engine)
    repository = AsyncMock()
    repository.get_chart_by_profile_engine_input.return_value = None
    with pytest.raises(ValueError, match="birth_time_clarification_required"):
        await worker.prepare_self_v3_chart(repository=repository, profile=profile, user_id=UUID(int=30))
    repository.get_chart_by_profile_engine_input.assert_not_awaited()
    engine.assert_not_called()


async def test_e29_02_06_cached_chart_requires_matching_proof() -> None:
    profile = _profile(date(2001, 1, 1), time(0), "UTC")
    repository = AsyncMock()
    chart = models.NatalChart(
        calculation_payload={"birth_time_proof": NatalTimingProvenance("unknown", None).as_payload()}
    )
    repository.get_chart_by_profile_engine_input.return_value = chart
    with pytest.raises(ValueError, match="birth_time_clarification_required"):
        await worker.prepare_self_v3_chart(repository=repository, profile=profile, user_id=UUID(int=30))


def test_e29_02_08_civil_day_and_fold() -> None:
    from app.modules.astrotype_v2.time_domain import birth_domain

    for day, hours in [(date(2024, 3, 10), 23), (date(2024, 11, 3), 25)]:
        day_span = birth_domain(day, "America/New_York", "unknown")
        assert day_span.size == hours * 3600
    day = date(2024, 11, 3)
    repeated = birth_domain(day, "America/New_York", "approximate", time(1, 30), tolerance=timedelta(seconds=1))
    assert repeated.size == 6 and len(repeated.spans) == 2
    assert [a.hour for a, b in repeated.spans] == [5, 6]
    with pytest.raises(ValueError):
        birth_domain(day, "America/New_York", "exact", time(1, 30))
    with pytest.raises(ValueError):
        birth_domain(date(2011, 12, 30), "Pacific/Apia", "unknown")


def test_e29_02_08_confirmed_bounds_only() -> None:
    from app.modules.astrotype_v2.time_domain import birth_domain

    day = date(2000, 1, 1)
    assert birth_domain(day, "UTC", "exact", time(0)).size == 1
    span = birth_domain(day, "UTC", "approximate", bounds=(datetime(1999, 12, 31, 23, 59), datetime(2000, 1, 1, 0, 1)))
    assert span.size == 121
    for zone in ("", "Not/Real", "UTC"):
        with pytest.raises(ValueError):
            birth_domain(day, zone, "approximate", time(1))
    with pytest.raises(ValueError):
        birth_domain(day, "Not/Real", "unknown")


def _span() -> BirthDomain:
    from app.modules.astrotype_v2.time_domain import birth_domain

    return birth_domain(date(2000, 1, 1), "UTC", "approximate", time(0, 0, 2), tolerance=timedelta(seconds=2))


def test_e29_02_09_every_distinct_second_is_required() -> None:
    from app.chart_engine.ephemeris import datetime_to_julian_day
    from app.modules.astrotype_v2.interval_proof import prove

    domain = _span()
    for t in domain:
        assert datetime_to_julian_day(t) == datetime_to_julian_day(t.replace(microsecond=999999))
    result = prove(
        domain,
        lambda t: {"turn": t.second == 2, "touch": t.second <= 4, "absent": False, "gap": None if t.second == 1 else 0},
    )
    assert result["turn"].status == "variable"
    assert result["touch"].value is True
    assert result["absent"].value is False
    assert result["gap"].status == "unverified"
    assert prove(domain, lambda t: {"x": True}, budget=2)["x"].status == "unverified"
    assert prove(domain, lambda t: {"x": True} if t.second else {})["x"].status == "unverified"


def _moving(t: datetime) -> list[PlanetPosition]:
    return [
        PlanetPosition("Moon", 359.99 if t.second == 2 else 0.01, 0, 1, "Aries", 0, 1),
        PlanetPosition(
            "Mercury", 45 + t.second / 10, 0, -1 if t.second == 3 else 1, "Taurus", 15, 1 if t.second < 3 else 2
        ),
        PlanetPosition("Ascendant", 5 + t.second, 0, 0, "Aries", 5, 1),
    ]


def test_e29_02_10_independent_position_properties() -> None:
    from app.modules.astrotype_v2.interval_claims import properties
    from app.modules.astrotype_v2.interval_proof import prove

    result = prove(_span(), lambda t: properties(_moving(t)))
    assert result["Moon.sign"].status == "variable"
    assert result["Mercury.sign"].value == "Taurus"
    assert result["Mercury.retrograde"].status == "variable"
    assert result["Mercury.longitude"].value is None


def test_e29_02_11_house_and_angle_are_separate() -> None:
    from app.modules.astrotype_v2.interval_claims import properties
    from app.modules.astrotype_v2.interval_proof import prove

    result = prove(_span(), lambda t: properties(_moving(t)))
    assert result["Mercury.house"].status == "variable"
    assert result["Ascendant.sign"].value == "Aries"
    assert result["Ascendant.longitude"].status == "variable"
    assert "Ascendant.house" not in result


def test_e29_02_12_orb_crossing_and_stable_pair() -> None:
    from app.modules.astrotype_v2.interval_claims import aspects
    from app.modules.astrotype_v2.interval_proof import Proof, prove

    def check(offset: float, budget: int = 5) -> dict[str, Proof]:
        def sample(t: datetime) -> dict[str, object]:
            a, b, _ = _moving(t)
            return aspects([replace(a, longitude=0.0), replace(b, longitude=offset + t.second / 10)])

        return prove(_span(), sample, budget=budget)

    key = "Mercury:Moon.aspect"
    assert check(65.8)[key].status == "variable"
    assert check(65.8, 2)[key].status == "unverified"
    assert check(65.6)[key].value == "sextile"
    assert check(65.6)["Mercury:Moon.orb_degrees"].value is None
    assert check(70)[key].value is False


def test_e29_02_13_no_renormalization_after_missing_member() -> None:
    from app.modules.astrotype_v2.interval_claims import aggregates, check_dependencies
    from app.modules.astrotype_v2.interval_proof import prove

    a, b, _ = _moving(next(iter(_span())))
    members = [a, replace(b, longitude=125.0)]
    stable = prove(_span(), lambda t: aggregates(members))
    assert stable["element:fire.share"].value == 1.0
    assert stable["element:fire.emphasis"].value is True
    result = check_dependencies(prove(_span(), lambda t: aggregates(members if t.second != 2 else [a])))
    assert result["element:fire.share"].value is None
    assert result["element:fire.emphasis"].value is None


@pytest.mark.parametrize(("day", "count"), [(date(2024, 3, 10), 46), (date(2024, 11, 3), 50), (date(2024, 1, 1), 48)])
def test_e29_02_16_grid(day: date, count: int) -> None:
    from app.modules.astrotype_v2.time_domain import birth_domain, grid

    domain = birth_domain(day, "America/New_York", "unknown")
    cells = grid(domain)
    assert len(cells) == count and len({t for cell in cells for t in cell}) == count + 1
    assert all(b - a == timedelta(minutes=30) for a, b in cells)
    assert list(BirthDomain(domain.zone, domain.accuracy, cells)) == list(domain)


def test_e29_02_16_fold_tail_and_exact() -> None:
    from app.modules.astrotype_v2.time_domain import birth_domain, grid

    day = date(2024, 11, 3)
    fold = birth_domain(day, "America/New_York", "approximate", time(1, 30), tolerance=timedelta(seconds=30))
    assert grid(fold) == fold.spans and len(fold.spans) == 2
    exact = birth_domain(day, "UTC", "exact", time(0))
    assert grid(exact) == exact.spans
    tail = birth_domain(day, "UTC", "approximate", time(12), tolerance=timedelta(minutes=15))
    assert [int((b - a).total_seconds()) for a, b in grid(tail)] == [1800, 1]


def test_e29_02_17_adaptive_witness_and_budget() -> None:
    from app.modules.astrotype_v2.interval_adaptive import adaptive
    from app.modules.astrotype_v2.interval_claims import aggregates, aspects, check_dependencies, properties
    from app.modules.astrotype_v2.interval_snapshot import ProofContext, pack, restore

    domain = _span()
    seen = []

    def sample(t: datetime) -> dict[str, object]:
        seen.append(t)
        mid = t.second == 2
        points = [
            PlanetPosition("Moon", 359.999999 if mid else 0.000001, 0, 12, "Aries", 0, 1 if mid else 2),
            PlanetPosition("Mercury", 66.000001, 0, -0.000001 if mid else 0.000001, "Gemini", 6, 1),
        ]
        # Touch the inclusive sextile boundary only at the midpoint.
        points[1] = replace(points[1], longitude=65.999999 if mid else 66.000003)
        return properties(points) | aspects(points) | aggregates(points) | {p.name + ".speed": p.speed for p in points}

    partial = check_dependencies(adaptive(domain, sample, budget=2, envelopes=True))
    assert partial["Mercury.sign"].value == "Gemini"
    assert partial["Moon.sign"].status == "unverified"
    assert partial["element:fire.share"].status == "unverified"
    assert len(seen) == 2
    seen.clear()
    full = check_dependencies(adaptive(domain, sample, budget=10, envelopes=True))
    for key in ("Moon.sign", "Moon.house", "Mercury.retrograde", "Mercury:Moon.aspect"):
        assert full[key].status == "variable", key
    assert len(seen) == len(set(seen))
    context = ProofContext(domain, "zone", "engine", "rule", "source")
    assert restore(context, pack(replace(context, method="swiss-all-utc-seconds-v1"), full)) is None


def test_e29_02_17_exclusive_end() -> None:
    from app.modules.astrotype_v2.interval_adaptive import adaptive

    start = datetime(2000, 1, 1, tzinfo=UTC)
    end = start + timedelta(days=1)
    seen = []

    def sample(t: datetime) -> dict[str, object]:
        seen.append(t)
        return {
            "Sun.speed": 1.0,
            "Sun.sign": "Aries" if t < end else "Taurus",
            "Sun.longitude": 15.0 if t < end else 31.0,
        }

    result = adaptive(BirthDomain("UTC", "unknown", ((start, end),)), sample, budget=100, envelopes=True)
    assert len(seen) == len(set(seen)) == 49
    assert result["Sun.sign"].value == "Aries" and result["Sun.sign"].covered == 86400
    assert result["Sun.longitude"].status == "unverified"
    seen.clear()
    adaptive(BirthDomain("UTC", "exact", ((start, start + timedelta(seconds=1)),)), sample, budget=1)
    assert seen == [start]


def test_e29_02_18_compare_every_claim() -> None:
    from scripts.benchmark_e29 import differences

    from app.modules.astrotype_v2.interval_proof import Proof

    stable = Proof("stable", False, 5, "complete")
    unknown = Proof("unverified", None, 1, "budget")
    assert differences({"a": stable, "b": unknown}, {"a": stable, "c": stable}) == {
        "b": "unverified → missing",
        "c": "missing → stable",
    }
    with pytest.raises(ValueError, match="false stability"):
        differences({"a": stable}, {"a": replace(stable, value=0)})


def test_e29_02_17_invalid_motion_fails_closed() -> None:
    from app.modules.astrotype_v2.interval_adaptive import adaptive

    start = datetime(2000, 1, 1, tzinfo=UTC)
    domain = BirthDomain("UTC", "unknown", ((start, start + timedelta(days=1)),))
    row: dict[str, object] = {
        "Sun.sign": "Aries",
        "Sun.longitude": 15.0,
        "Sun.speed": 100.0,
        "Moon.sign": "Cancer",
        "Moon.longitude": 105.0,
        "Moon.speed": 12.0,
    }
    result = adaptive(domain, lambda t: row, budget=49, envelopes=True)
    assert result["Sun.sign"].status == "unverified"
    assert result["Moon.sign"].value == "Cancer"
    assert adaptive(domain, lambda t: row, envelopes=False)["Moon.sign"].status == "unverified"


def test_e29_02_17_strict_geocentric_backend(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.chart_engine import ephemeris

    if not ephemeris._HAS_SWISSEPH:
        pytest.skip("Swiss unavailable")
    swe = pytest.importorskip("swisseph")
    calc = Mock(wraps=swe.calc_ut)
    monkeypatch.setattr(swe, "calc_ut", calc)
    ephemeris.strict_chart_inputs(datetime(2000, 1, 1, tzinfo=UTC), 52.0, 12.0)
    assert calc.call_args_list[0].args[2] == swe.FLG_SPEED | swe.FLG_MOSEPH


def test_e29_02_17_no_unvalidated_envelopes_in_worker(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.chart_engine import ephemeris

    monkeypatch.setattr(ephemeris, "strict_engine_version", lambda: "unsupported")

    if not ephemeris._HAS_SWISSEPH:
        pytest.skip("Swiss unavailable")
    profile = replace(_profile(date(2000, 1, 1), time(12), "UTC"), birth_time=None, birth_time_accuracy="unknown")
    with pytest.raises(ValueError, match="insufficient_core"):
        worker.prepare_self_v3_evidence(profile, zone_version="test", accepts_core=lambda c: True)


@pytest.mark.parametrize("name,speed", [("Lilith", 0.111), ("North Node", -0.05)])
def test_e29_02_17_lunar_points(name: str, speed: float) -> None:
    from app.modules.astrotype_v2.interval_adaptive import adaptive

    start = datetime(2000, 1, 1, tzinfo=UTC)
    domain = BirthDomain("UTC", "unknown", ((start, start + timedelta(days=1)),))
    row: dict[str, object] = {
        name + ".longitude": 125.0,
        name + ".sign": "Leo",
        name + ".speed": speed,
        name + ".retrograde": speed < 0,
        "Sun.longitude": 65.0,
        "Sun.speed": 1.0,
        name + ":Sun.aspect": "sextile",
    }
    result = adaptive(domain, lambda t: row, budget=49, envelopes=True)
    assert result[name + ".sign"].value == "Leo"
    assert result[name + ".retrograde"].value is (speed < 0)
    assert result[name + ":Sun.aspect"].value == "sextile"
    row[name + ".longitude"] = 120.00001
    row[name + ".speed"] = 0.00001
    result = adaptive(domain, lambda t: row, budget=49, envelopes=True)
    assert result[name + ".sign"].status == result[name + ".retrograde"].status == "unverified"


def test_e29_02_17_shared_orb_error() -> None:
    from app.modules.astrotype_v2.interval_adaptive import _bounds

    row: dict[str, object] = {
        "Pluto.longitude": 251.0,
        "Uranus.longitude": 314.0,
        "Pluto.speed": 0.035,
        "Uranus.speed": 0.05,
        "Pluto:Uranus.aspect": "sextile",
        "Pluto:Uranus.applying": False,
    }
    key = "Pluto:Uranus.applying"
    assert key in _bounds(row, 1800)
    row["Uranus.speed"] = 0.036
    assert key not in _bounds(row, 1800)
    row["Uranus.speed"] = 0.05
    row["Uranus.longitude"] = 310.9925
    assert key not in _bounds(row, 1800)


def test_e29_02_17_real_day_and_node_station() -> None:
    from app.chart_engine import ephemeris
    from app.modules.astrotype_v2.interval_snapshot import ProofContext, restore
    from app.modules.astrotype_v2.time_domain import birth_domain

    if not ephemeris._HAS_SWISSEPH or ephemeris.strict_engine_version() != "2.10.03":
        pytest.skip("Pinned Swiss backend required")
    for day in (date(2000, 1, 1), date(2024, 1, 17)):
        profile = replace(
            _profile(day, time(12), "UTC"),
            birth_time=None,
            birth_time_accuracy="unknown",
            latitude=52.0,
            longitude=12.0,
        )
        data = worker.prepare_self_v3_evidence(profile, zone_version="test", accepts_core=lambda c: "Mercury.sign" in c)
        ctx = data.snapshot["context"]
        standard = ProofContext(birth_domain(day, "UTC", "unknown"), "test", ctx["engine"], ctx["rule"], ctx["source"])
        assert restore(standard, data.snapshot) is not None
        assert restore(replace(standard, method="swiss-grid-1800-moshier-v3:experimental"), data.snapshot) is None
        with pytest.raises(ValueError, match="coverage"):
            worker.prepare_self_v3_evidence(profile, zone_version="test", accepts_core=lambda c: True, budget=3)
        partial = worker.prepare_self_v3_evidence(
            profile, zone_version="test", accepts_core=lambda c: "Mercury.sign" in c, budget=49
        )
        assert (
            "Mercury.longitude" not in partial.claims and partial.claims["Mercury.sign"] == data.claims["Mercury.sign"]
        )
        if day.year == 2000:
            assert data.claims["Lilith.sign"] == "Sagittarius" and data.claims["North Node.sign"] == "Leo"
            assert data.claims["Pluto:Uranus.applying"] is False
            assert data.snapshot["proofs"]["Mercury:Moon.aspect"]["value"] is False
        else:
            assert data.snapshot["proofs"]["North Node.retrograde"]["status"] == "variable"
            assert "North Node.retrograde" not in data.claims


def test_e29_02_17_acceptance_protocol() -> None:
    from scripts.accept_e29 import check_recall, controls, corpus

    assert len(set(corpus())) == 100 and len(controls) == 5
    assert {d.year for d, _, _, _ in corpus()} >= {1800, 2100}
    check_recall(95, 100)
    for n, total in [(0, 0), (949, 1000)]:
        with pytest.raises(ValueError):
            check_recall(n, total)
