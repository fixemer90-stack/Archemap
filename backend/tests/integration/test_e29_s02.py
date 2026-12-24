"""E29: compare the worker fact snapshot across fresh PostgreSQL sessions."""

import json
from datetime import UTC, date, datetime, time
from unittest.mock import Mock
from uuid import uuid4

import pytest
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.chart_engine.types import Aspect, ChartData, PlanetPosition
from app.modules.astrotype_v2 import models
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.profiles.models import PersonProfile
from app.modules.users.models import User
from workers.tasks import astrotype_v2 as worker


def _snapshot(chart: models.NatalChart, facts: list[models.NatalFact], links: list[models.NatalFactEvidence]) -> str:
    # JSON text comparison distinguishes booleans, integers, floats and nulls.
    return json.dumps(
        {
            "timing": chart.calculation_payload,
            "facts": {f.fact_key: [str(f.id), f.source_version, f.summary, f.payload] for f in facts},
            "links": {
                str(link.id): [str(link.fact_id), link.source_table, str(link.source_id), link.source_key, link.payload]
                for link in links
            },
        },
        sort_keys=True,
        allow_nan=False,
    )


@pytest.mark.usefixtures("_setup_database")
async def test_e29_02_07_reload(db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch) -> None:
    sessions = async_sessionmaker(db_session.bind, expire_on_commit=False)
    results = []
    for retrograde in (False, True):
        async with sessions() as writer:
            uid = uuid4()
            writer.add(User(id=uid, email=f"{uid}@example.invalid", name="PRIVATE_NAME", hashed_password="unused"))  # noqa: S106
            await writer.flush()
            profile = PersonProfile(
                id=uuid4(),
                user_id=uid,
                name="PRIVATE_NAME",
                birth_place="PRIVATE_CITY",
                birth_date=date(2000, 1, 1),
                birth_time=time(0),
                birth_time_accuracy="exact",
                latitude=51.123456,
                longitude=12.345678,
                timezone="UTC",
            )
            writer.add(profile)
            await writer.flush()
            data = ChartData(
                datetime(2000, 1, 1, tzinfo=UTC),
                profile.latitude,
                profile.longitude,
                "UTC",
                planets=[
                    PlanetPosition("Mercury", 0.0, 0.0, -0.5 if retrograde else 0.5, "Aries", 0.0, None),
                    PlanetPosition("Saturn", 61.12345678, 0.0, 0.2, "Gemini", 1.12345678, 2),
                ],
                aspects=[Aspect("Mercury", "Saturn", "sextile", 60.0, 1.12345678, False)],
            )
            monkeypatch.setattr(worker, "build_chart", Mock(return_value=data))
            repo = AstrotypeV2Repository(writer)
            chart = await worker.prepare_self_v3_chart(repository=repo, profile=profile, user_id=uid)
            cid = chart.id
            positions = await repo.list_planet_positions_for_chart(cid)
            aspects = await repo.list_aspects_for_chart(cid)
            balances = await repo.list_balances_for_chart(cid)
            patterns = await repo.list_patterns_for_chart(cid)
            facts, links = await worker._create_fact_rows(
                repository=repo,
                chart_id=cid,
                positions=positions,
                aspects=aspects,
                balances=balances,
                patterns=patterns,
            )
            assert {f.fact_type for f in facts} == {"placement", "balance", "pattern", "aspect"}
            assert {x.source_id for x in links} == {x.id for x in [*positions, *aspects, *balances, *patterns]}
            assert len(links) == len(facts)
            expected = _snapshot(chart, facts, links)
            await writer.commit()
        async with sessions() as reader:
            repo = AstrotypeV2Repository(reader)
            stored = await repo.get_chart(cid)
            assert stored is not None and stored.calculation_payload["birth_time_proof"]["synthetic_noon"] is False
            loaded = await repo.list_facts_for_chart(cid)
            evidence = [row for fact in loaded for row in await repo.list_fact_evidence(fact.id)]
            actual = _snapshot(stored, loaded, evidence)
            assert actual == expected
            assert all(marker not in actual for marker in ("PRIVATE_NAME", "PRIVATE_CITY", "51.123456", "12.345678"))
            payloads = {f.fact_key: f.payload for f in loaded}
            mercury = payloads["placement:mercury:aries:no_house"]
            assert mercury["house_number"] is None and mercury["longitude"] == 0.0
            assert mercury["retrograde"] is retrograde
            assert payloads["aspect:mercury:saturn:sextile"]["orb_degrees"] == 1.12345678
            for f in loaded:
                if f.fact_type in ("balance", "pattern"):
                    assert set(f.payload["lineage"]["members"]) <= payloads.keys()
            results.append(mercury)
    assert results[1] == {**results[0], "retrograde": True}


@pytest.mark.usefixtures("_setup_database")
async def test_e29_02_14_proof_round_trip(db_session: AsyncSession) -> None:
    from dataclasses import replace
    from datetime import timedelta

    from sqlalchemy import text

    from app.modules.astrotype_v2.interval_proof import prove
    from app.modules.astrotype_v2.interval_snapshot import ProofContext, pack, restore
    from app.modules.astrotype_v2.time_domain import birth_domain

    domain = birth_domain(
        date(2024, 11, 3), "America/New_York", "approximate", time(1, 30), tolerance=timedelta(seconds=1)
    )
    context = ProofContext(domain, "test-zone", "test-engine", "test-rule", "synthetic-source")
    proofs = prove(domain, lambda t: {"a": False, "b": t.hour, "c": None, "d": ["Moon", "Sun"]})
    payload = pack(context, proofs)
    sessions = async_sessionmaker(db_session.bind, expire_on_commit=False)
    # Isolated JSONB boundary. Publication tables belong to S04.
    async with sessions() as writer:
        await writer.execute(text("CREATE TABLE e29_test_proofs (payload jsonb NOT NULL)"))
        await writer.execute(
            text("INSERT INTO e29_test_proofs VALUES (CAST(:data AS jsonb))"), {"data": json.dumps(payload)}
        )
        await writer.commit()
    try:
        async with sessions() as reader:
            stored = await reader.scalar(text("SELECT payload FROM e29_test_proofs"))
            assert restore(context, stored) == proofs
            assert restore(context, {"synthetic_noon": True}) is None
            assert restore(replace(context, rule="next"), stored) is None
            assert restore(replace(context, source="other"), stored) is None
            changed = replace(domain, spans=domain.spans[:1])
            assert restore(replace(context, domain=changed), stored) is None
            stored["proofs"]["a"]["covered"] = 1
            assert restore(context, stored) is None
    finally:
        async with sessions.begin() as cleanup:
            await cleanup.execute(text("DROP TABLE e29_test_proofs"))


def test_e29_02_15_only_stable_evidence_reaches_core(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.chart_engine import ephemeris
    from app.modules.astrotype_v2 import interval_admission as admission

    profile = worker._RevisionChartInput(uuid4(), date(2000, 1, 1), None, "unknown", "PRIVATE", 52.0, 12.0, "UTC")
    seen = []

    def positions(t: datetime, lat: float, lon: float) -> list[PlanetPosition]:
        seen.append(t.second)
        return [
            PlanetPosition("Moon", 359.99 if t.hour == 12 else 0.1, 0, 1, "Aries", 0, 1 if t.hour == 12 else 2),
            PlanetPosition("Mercury", 45 + t.hour / 100, 0, 1, "Taurus", 15, 1),
        ]

    monkeypatch.setattr(admission, "strict_positions", positions)
    monkeypatch.setattr(admission, "_VALIDATED_ENGINES", frozenset({"2.10.03"}))
    monkeypatch.setattr(ephemeris, "strict_engine_version", lambda: "2.10.03")
    provider = Mock(side_effect=AssertionError("Unexpected LLM call"))
    monkeypatch.setattr(worker, "get_llm_provider", provider)

    def core(claims: dict[str, object]) -> bool:
        assert "Moon.sign" not in claims and "Moon.house" not in claims
        assert "Mercury.longitude" not in claims
        return claims.get("Mercury.sign") == "Taurus"

    result = worker.prepare_self_v3_evidence(profile, accepts_core=core, zone_version="test")
    assert 49 <= len(seen) <= 192
    assert result.claims["Mercury.sign"] == "Taurus"
    assert "PRIVATE" not in json.dumps(result.snapshot)
    assert result.snapshot["proofs"]["Moon.sign"]["status"] == "variable"
    with pytest.raises(ValueError, match="coverage"):
        worker.prepare_self_v3_evidence(profile, accepts_core=core, zone_version="test", budget=3)
    provider.assert_not_called()


def test_e29_02_15_strict_engine_and_no_core(monkeypatch: pytest.MonkeyPatch) -> None:
    from app.chart_engine import ephemeris

    profile = worker._RevisionChartInput(uuid4(), date(2000, 1, 1), time(12), "exact", "PRIVATE", 52.0, 12.0, "UTC")
    provider = Mock(side_effect=AssertionError("Unexpected LLM call"))
    monkeypatch.setattr(worker, "get_llm_provider", provider)
    if ephemeris._HAS_SWISSEPH:
        result = worker.prepare_self_v3_evidence(profile, accepts_core=lambda c: "Sun.sign" in c, zone_version="test")
        assert "Sun.longitude" in result.claims
        with pytest.raises(ValueError, match="insufficient_core"):
            worker.prepare_self_v3_evidence(profile, accepts_core=lambda c: False, zone_version="test")
    monkeypatch.setattr(ephemeris, "_HAS_SWISSEPH", False)
    with pytest.raises(ValueError, match="unavailable"):
        worker.prepare_self_v3_evidence(profile, accepts_core=lambda c: True, zone_version="test")
    provider.assert_not_called()
