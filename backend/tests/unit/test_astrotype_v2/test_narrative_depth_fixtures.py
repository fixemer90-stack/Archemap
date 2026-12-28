"""Archived prose is not re-evaluated against retired depth gates."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, cast

import pytest

from app.modules.astrotype_v2.schemas import ReportSegmentOutputV2
from app.modules.astrotype_v2.segment_validation import public_legacy_prose

FIXTURE_DIR = Path(__file__).resolve().parents[2] / "fixtures" / "astrotype_v2" / "narrative_depth"


def _load_fixture(name: str) -> dict[str, Any]:
    return cast(dict[str, Any], json.loads((FIXTURE_DIR / name).read_text()))


@pytest.mark.parametrize(
    "fixture_name",
    [
        "positive_simulated_core_pattern.json",
        "negative_shallow_80_words.json",
        "negative_raw_fact_dump.json",
        "negative_generic_filler.json",
        "negative_missing_mature_expression.json",
        "negative_missing_lived_manifestation.json",
    ],
)
def test_historical_depth_examples_remain_readable(fixture_name: str) -> None:
    fixture = _load_fixture(fixture_name)
    assert fixture["generation_mode"] == "simulated_llm"
    output = ReportSegmentOutputV2.model_validate(fixture["segment"])
    assert public_legacy_prose(output.body) == output.body
