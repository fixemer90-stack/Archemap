"""S03 allowlist and lossless projection contracts."""

from copy import deepcopy
from typing import Any

import pytest

from app.modules.tarot.projection import NatalProjectionError, project_natal


def chart_data() -> dict[str, Any]:
    return {
        "planets": [
            {
                "name": "Sun",
                "sign": "Aries",
                "degree": 0,
                "house": None,
                "is_retrograde": False,
                "longitude": 111,
                "speed": 7,
            }
        ],
        "houses": [{"number": i, "sign": "Aries", "longitude": (i - 1) * 30} for i in range(1, 13)],
        "aspects": [
            {
                "planet_a": "Sun",
                "aspect_type": "conjunction",
                "planet_b": "Moon",
                "orb": 0,
                "is_applying": False,
                "angle": 987,
            }
        ],
        "birth_datetime": "private-date-token",
        "latitude": 1234,
        "socionics": {"type": "private-type-token"},
    }


def features() -> dict[str, int]:
    return dict(fire=0, earth=2, air=3, water=4, cardinal=5, fixed=6, mutable=7, socionics=123)


def test_sources_round_trip_without_private_fields_or_second_rounding() -> None:
    registration = chart_data()
    recalculated = deepcopy(registration)
    recalculated["planets"][0]["sign_degree"] = recalculated["planets"][0].pop("degree")
    native = project_natal(registration, features(), "unknown")
    assert native == project_natal(recalculated, features(), "unknown")
    for key in ("planets", "houses", "aspects"):
        group = native[key]
        expected = [{name: row[name] for name in group["fields"]} for row in registration[key]]
        assert [dict(zip(group["fields"], row, strict=True)) for row in group["rows"]] == expected
    assert native["balance"]["rows"] == [[0, 2, 3, 4, 5, 6, 7]]
    assert set(native) == {"time_accuracy", "planets", "houses", "aspects", "balance"}


@pytest.mark.parametrize("defect", ["degree", "sign", "balance", "house", "nan", "alias_none", "time"])
def test_refuses_incomplete_or_conflicting_input(defect: str) -> None:
    chart, balance, accuracy = chart_data(), features(), "unknown"
    if defect == "degree":
        chart["planets"][0]["sign_degree"] = 1
    elif defect == "sign":
        del chart["planets"][0]["sign"]
    elif defect == "balance":
        del balance["water"]
    elif defect == "house":
        chart["houses"][-1]["number"] = 11
    elif defect == "nan":
        chart["aspects"][0]["orb"] = float("nan")
    elif defect == "alias_none":
        chart["planets"][0]["sign_degree"] = None
    else:
        accuracy = "guessed"
    with pytest.raises(NatalProjectionError):
        project_natal(chart, balance, accuracy)
