"""Self task retirement and shared chart persistence."""

from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, time
from types import SimpleNamespace
from typing import Any, cast

import pytest

from app.modules.astrotype_v2 import models
from workers.celery_app import app
from workers.tasks import astrotype_v2


def test_retired_tasks_accept_redelivery_without_dispatch(monkeypatch: pytest.MonkeyPatch) -> None:
    from unittest.mock import Mock

    dispatch = Mock(side_effect=AssertionError)
    monkeypatch.setattr(app, "send_task", dispatch)
    generate = app.tasks["astrotype_v2.generate_natal_report"]
    reconcile = app.tasks["astrotype_v2.reconcile_interrupted_narratives"]
    assert generate == astrotype_v2.generate_natal_report_v2
    assert reconcile == astrotype_v2.reconcile_interrupted_narratives
    for _ in range(2):
        for extra in ({}, {"revision_id": "private-revision", "force": True}):
            assert generate.run(
                profile_id="private-profile", user_id="private-user", generation_id="private-job", **extra
            ) == {"status": "retired"}
        assert reconcile.run() == 0
    dispatch.assert_not_called()


def test_only_v3_self_dispatch_is_scheduled() -> None:
    scheduled = {entry["task"] for entry in app.conf.beat_schedule.values()}
    assert "self_v3.dispatch" in scheduled
    assert not any(name.startswith("astrotype_v2.") for name in scheduled)
    assert "self_v3.generate" in app.tasks


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("birth_time_accuracy", "profile_birth_time", "expected_proof"),
    [
        (
            "exact",
            time(8, 45),
            {
                "contract_version": "natal-timing-proof-v1",
                "birth_time_confidence": "exact",
                "user_supplied_time": True,
                "synthetic_noon": False,
            },
        ),
        (
            "unknown",
            time(12, 0),
            {
                "contract_version": "natal-timing-proof-v1",
                "birth_time_confidence": "unknown",
                "user_supplied_time": False,
                "synthetic_noon": True,
            },
        ),
        (
            "approximate",
            time(8, 45),
            {
                "contract_version": "natal-timing-proof-v1",
                "birth_time_confidence": "approximate",
                "user_supplied_time": True,
                "synthetic_noon": False,
            },
        ),
    ],
)
async def test_worker_persists_canonical_timing_proof_from_profile_accuracy(
    monkeypatch: pytest.MonkeyPatch,
    birth_time_accuracy: str,
    profile_birth_time: time,
    expected_proof: dict[str, object],
) -> None:
    from app.chart_engine.types import ChartData
    from workers.tasks import astrotype_v2

    class _ChartRepository:
        async def get_chart_by_profile_engine_input(self, **_: object) -> None:
            return None

    profile = SimpleNamespace(
        id=uuid.uuid4(),
        birth_date=date(1990, 1, 1),
        birth_time=profile_birth_time,
        birth_time_accuracy=birth_time_accuracy,
        birth_place="Moscow",
        latitude=55.7558,
        longitude=37.6173,
        timezone="Europe/Moscow",
    )
    chart_data = ChartData(
        birth_datetime=datetime(1990, 1, 1, 5, 45, tzinfo=UTC),
        latitude=profile.latitude,
        longitude=profile.longitude,
        timezone=profile.timezone,
        planets=[],
        houses=[],
        aspects=[],
        house_system="P",
        ayanamsa=0.0,
    )
    monkeypatch.setattr(astrotype_v2, "build_chart", lambda **_: chart_data)

    async def fake_persist(*_: object, **__: object) -> None:
        return None

    monkeypatch.setattr(astrotype_v2, "persist_natal_chart_rows", fake_persist)

    chart = await astrotype_v2._get_or_create_chart(
        repository=cast(Any, _ChartRepository()),
        profile=cast(Any, profile),
        user_id=uuid.uuid4(),
    )

    assert chart.calculation_payload["birth_time_proof"] == expected_proof


@pytest.mark.asyncio
async def test_worker_does_not_reuse_legacy_pre_provenance_chart_for_same_input(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from app.chart_engine.types import ChartData
    from workers.tasks import astrotype_v2

    profile = SimpleNamespace(
        id=uuid.uuid4(),
        birth_date=date(1990, 1, 1),
        birth_time=time(8, 45),
        birth_time_accuracy="exact",
        birth_place="Moscow",
        latitude=55.7558,
        longitude=37.6173,
        timezone="Europe/Moscow",
    )
    legacy_chart = models.NatalChart(
        id=uuid.uuid4(),
        user_id=uuid.uuid4(),
        profile_id=profile.id,
        engine_version="0.1.5",
        input_hash="legacy-input",
        birth_datetime_utc=datetime(1990, 1, 1, 5, 45, tzinfo=UTC),
        timezone=profile.timezone,
        latitude=profile.latitude,
        longitude=profile.longitude,
        house_system="P",
        calculation_payload={},
    )

    class _ChartRepository:
        def __init__(self) -> None:
            self.requested_versions: list[str] = []

        async def get_chart_by_profile_engine_input(self, **kwargs: object) -> models.NatalChart | None:
            engine_version = cast(str, kwargs["engine_version"])
            self.requested_versions.append(engine_version)
            return legacy_chart if engine_version == legacy_chart.engine_version else None

    chart_data = ChartData(
        birth_datetime=datetime(1990, 1, 1, 5, 45, tzinfo=UTC),
        latitude=profile.latitude,
        longitude=profile.longitude,
        timezone=profile.timezone,
        planets=[],
        houses=[],
        aspects=[],
        house_system="P",
        ayanamsa=0.0,
    )
    monkeypatch.setattr(astrotype_v2, "build_chart", lambda **_: chart_data)
    persisted: list[models.NatalChart] = []

    async def fake_persist(_: object, rows: object) -> None:
        persisted.append(cast(Any, rows).chart)

    monkeypatch.setattr(astrotype_v2, "persist_natal_chart_rows", fake_persist)
    repository = _ChartRepository()

    chart = await astrotype_v2._get_or_create_chart(
        repository=cast(Any, repository),
        profile=cast(Any, profile),
        user_id=legacy_chart.user_id,
    )

    assert repository.requested_versions == ["0.1.6"]
    assert chart is persisted[0]
    assert chart.id != legacy_chart.id
    assert chart.engine_version == "0.1.6"
    assert chart.calculation_payload["birth_time_proof"] == {
        "contract_version": "natal-timing-proof-v1",
        "birth_time_confidence": "exact",
        "user_supplied_time": True,
        "synthetic_noon": False,
    }
    assert legacy_chart.calculation_payload == {}
