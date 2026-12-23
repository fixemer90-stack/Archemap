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
