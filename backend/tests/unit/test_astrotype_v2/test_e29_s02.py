"""E29 Self: verify local birth time at the engine boundary."""

from datetime import UTC, date, datetime, time
from unittest.mock import AsyncMock, Mock
from uuid import UUID

import pytest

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
