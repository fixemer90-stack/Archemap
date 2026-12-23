"""E29 checks at the Self V2 provider boundary. Never send real HTTP."""

import json
from typing import Any
from uuid import UUID

import httpx
import pytest

from app.modules.astrotype_v2.fact_extractor import build_placement_fact_rows
from app.modules.astrotype_v2.llm_segments import StructuredSegmentProviderAdapter, build_segment_prompt
from app.modules.astrotype_v2.models import NatalPlanetPosition
from app.modules.astrotype_v2.outline import SECTION_ORDER, build_report_outline_v2
from app.modules.astrotype_v2.segment_inputs import build_section_render_inputs_v2
from app.modules.astrotype_v2.synthesis import build_natal_synthesis_row
from app.modules.llm.providers.deepseek import DeepSeekProvider
from workers.tasks.astrotype_v2 import _synthesis_contract


class CapturedRequestError(Exception):
    """Stop before the transport sends a byte."""


def _provider() -> DeepSeekProvider:
    return DeepSeekProvider(api_key="offline", model="offline", timeout_seconds=1, max_retries=0)


@pytest.mark.asyncio
async def test_e29_01_01_v2_mercury_wire_baseline(monkeypatch: pytest.MonkeyPatch) -> None:
    """Characterization on a42864d, not a requirement for V3."""
    chart_id = UUID(int=29)
    adapter = StructuredSegmentProviderAdapter(provider=_provider(), provider_name="deepseek", model_name="offline")
    messages: list[list[dict[str, str]]] = []

    async def capture(self: httpx.AsyncClient, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        messages.append(json.loads(request.content)["messages"])
        raise CapturedRequestError

    monkeypatch.setattr(httpx.AsyncClient, "send", capture)

    async def snapshot(retrograde: bool, sign: str = "Taurus") -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
        positions = [
            NatalPlanetPosition(
                chart_id=chart_id,
                body=body,
                longitude=75.25 if body == "Mercury" and sign == "Gemini" else 45.25,
                sign=sign if body == "Mercury" else "Taurus",
                sign_degree=15.25,
                house_number=10,
                retrograde=body == "Mercury" and retrograde,
            )
            for body in ("Sun", "Mercury", "Moon", "Mars", "Venus", "Jupiter")
        ]
        facts, _ = build_placement_fact_rows(chart_id=chart_id, positions=positions)
        row = build_natal_synthesis_row(chart_id=chart_id, facts=facts, facts_version="v2.0")
        synthesis = _synthesis_contract(chart_id, row)
        sections = build_section_render_inputs_v2(
            outline=build_report_outline_v2(synthesis=synthesis), synthesis=synthesis
        )
        assert len(sections) == 6
        assert [x.section_id for x in sections] == SECTION_ORDER
        wire = {}
        for section in sections:
            messages.clear()
            with pytest.raises(CapturedRequestError):
                await adapter.generate_segment(prompt=build_segment_prompt(section), section_input=section)
            (pair,) = messages
            assert [m["role"] for m in pair] == ["system", "user"]
            assert json.loads(pair[1]["content"])["section_id"] == section.section_id
            wire[section.section_id] = pair
        return {f.payload["body"]: f.payload for f in facts}, row.payload, wire

    direct, first, original = await snapshot(False)
    retro, second, changed = await snapshot(True)
    assert direct["Mercury"]["retrograde"] is False
    assert retro == {**direct, "Mercury": {**direct["Mercury"], "retrograde": True}}
    assert first == second
    assert original == changed
    _, _, control = await snapshot(False, "Gemini")
    assert original["perception_and_mind"] != control["perception_and_mind"]
