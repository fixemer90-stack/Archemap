"""Legacy schema fixture for generic provider tests; no Self V2 runner."""

from __future__ import annotations

import uuid

from app.modules.astrotype_v2.outline import build_report_outline_v2
from app.modules.astrotype_v2.schemas import SectionRenderInputV2
from app.modules.astrotype_v2.segment_inputs import build_section_render_inputs_v2
from app.modules.astrotype_v2.synthesis import NatalSynthesisV2, SynthesisThemeV2


def _theme(theme_id: str, section: str, evidence_id: str) -> SynthesisThemeV2:
    return SynthesisThemeV2(
        id=theme_id,
        title=theme_id,
        summary=f"{theme_id} summary",
        primary_section=section,
        fact_keys=(f"fact:{theme_id}",),
        evidence_ids=(evidence_id,),
        weight=0.9,
        confidence=1.0,
        polarity=None,
        fact_type="placement",
    )


def _section_input() -> SectionRenderInputV2:
    chart_id = uuid.uuid4()
    synthesis = NatalSynthesisV2(
        chart_id=chart_id,
        source_version="v2.0",
        dominant_themes=(
            _theme("theme:core:sun", "core_pattern", "ev:sun"),
            _theme("theme:mind:mercury", "perception_and_mind", "ev:mercury"),
            _theme("theme:emotion:moon", "emotional_regulation", "ev:moon"),
            _theme("theme:agency:mars", "agency_and_desire", "ev:mars"),
        ),
        input_fact_keys=[
            "fact:theme:agency:mars",
            "fact:theme:core:sun",
            "fact:theme:emotion:moon",
            "fact:theme:mind:mercury",
        ],
    )
    outline = build_report_outline_v2(synthesis=synthesis, source_version="v2.0")
    return build_section_render_inputs_v2(outline=outline, synthesis=synthesis)[0]


def test_v2_prompt_and_runner_are_removed() -> None:
    from app.modules.astrotype_v2 import llm_segments

    assert not hasattr(llm_segments, "build_segment_prompt")
    assert not hasattr(llm_segments, "run_segment_generation_v2")
    assert not hasattr(llm_segments, "StructuredSegmentProviderAdapter")
