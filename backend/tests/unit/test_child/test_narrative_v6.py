# ruff: noqa: RUF001
"""E26: free narrative, typed bases and semantic acceptance (no live provider)."""

from __future__ import annotations

import re
from datetime import date
from typing import Any
from uuid import uuid4

import pytest
from tests.unit.test_child.test_content_v2 import _middle_facts

from app.modules.child import models
from app.modules.child.assembly import assemble_child_report_payload
from app.modules.child.guidance_facts import ChildGuidanceFacts
from app.modules.child.narrative import (
    ChildNarrativeValidationError,
    build_child_section_inputs,
    run_child_segment_generation,
)
from app.modules.child.narrative_v6 import (
    BASIS_CONTRACT_VERSION,
    INPUT_VERSION_V6,
    OUTPUT_VERSION_V3,
    PROMPT_VERSION_V6,
    ChildNarrativeClaimV3,
    ChildNarrativeV6ViolationError,
    ChildProviderOutputV3,
    ChildSectionFactV6,
    ChildSectionRenderInputV6,
    assert_boundary_contract_coverage,
    build_inputs_v6,
    build_prompt_v6,
    validate_v6_output,
)
from app.modules.child.pdf import render_child_report_html
from app.modules.child.presentation import compose_child_report_presentation
from app.modules.child.prompts.v1 import SECTION_METADATA
from app.modules.child.quality import (
    COMMON_SECTION_BOUNDARIES,
    SECTION_BOUNDARY_VERSION,
    section_boundaries,
)


def _facts() -> ChildGuidanceFacts:
    return _middle_facts(contract_version="child-guidance-facts-v4")


def _inputs() -> dict[str, ChildSectionRenderInputV6]:
    return {
        item.section_key: ChildSectionRenderInputV6.model_validate(item.model_dump())
        for item in build_child_section_inputs(_facts(), prompt_version=PROMPT_VERSION_V6)
    }


def _output(section_input: ChildSectionRenderInputV6, claims: list[dict[str, Any]]) -> ChildProviderOutputV3:
    parsed = [ChildNarrativeClaimV3.model_validate(claim) for claim in claims]
    return ChildProviderOutputV3(
        contract_version=OUTPUT_VERSION_V3,
        section_key=section_input.section_key,
        title=section_input.section_title,
        body=" ".join(claim.text for claim in parsed),
        claims=parsed,
    )


def _section_with(owned_min: int = 2, *, only_calculation: bool = False) -> ChildSectionRenderInputV6:
    for section in _inputs().values():
        if len(section.owned_facts) < owned_min:
            continue
        if only_calculation and any(
            ChildSectionFactV6.model_validate(f.model_dump()).basis_kind != "calculation" for f in section.owned_facts
        ):
            continue
        return section
    raise AssertionError("fixture section not found")


def _section_with_conditional() -> tuple[ChildSectionRenderInputV6, ChildSectionFactV6]:
    for section in _inputs().values():
        for fact in section.owned_facts:
            typed = ChildSectionFactV6.model_validate(fact.model_dump())
            if typed.conditional:
                return section, typed
    raise AssertionError("fixture has no low-confidence basis")


def test_every_section_has_versioned_prohibitions_and_no_required_composition() -> None:
    assert_boundary_contract_coverage()
    assert SECTION_BOUNDARY_VERSION == "child-section-boundaries-v1"
    codes: set[str] = set()
    for key in SECTION_METADATA:
        boundaries = section_boundaries(key)
        assert boundaries, key
        assert all(boundary.prohibition.startswith("Не ") for boundary in boundaries)
        codes.update(boundary.code for boundary in boundaries)
    assert len(codes) == sum(len(section_boundaries(key)) for key in SECTION_METADATA)
    # Common prohibitions are limits, never a positive phrase template.
    assert all(len(item.prohibition) > 20 for item in COMMON_SECTION_BOUNDARIES)
    inputs = _inputs()
    assert set(inputs) == set(SECTION_METADATA)


def test_projection_is_typed_and_carries_no_lineage_identifiers() -> None:
    facts = _facts()
    inputs = [ChildSectionRenderInputV6.model_validate(item.model_dump()) for item in build_inputs_v6(facts)]
    assert [item.contract_version for item in inputs] == [INPUT_VERSION_V6] * len(inputs)
    assert inputs == [
        ChildSectionRenderInputV6.model_validate(item.model_dump()) for item in build_inputs_v6(facts)
    ]  # deterministic, stable hash source
    dumped = " ".join(item.model_dump_json() for item in inputs)
    assert re.search(r"[0-9a-f]{8}-[0-9a-f]{4}-", dumped) is None
    assert "raw_chart" not in dumped and "raw_answers" not in dumped and "birth_time" not in dumped
    for item in inputs:
        assert item.boundary_version == SECTION_BOUNDARY_VERSION
        assert item.basis_contract_version == BASIS_CONTRACT_VERSION
        assert item.boundaries
        for fact in item.owned_facts:
            typed = ChildSectionFactV6.model_validate(fact.model_dump())
            assert typed.basis_kind in {
                "observation",
                "calculation",
                "age_context",
                "adult_action",
                "risk",
                "data_state",
            }
            assert typed.approved_text and typed.limit_note
    prompt = build_prompt_v6(ChildSectionRenderInputV6.model_validate(inputs[0].model_dump()))
    assert "not a phrase to copy" in prompt and "child-segment-prompt-v6" not in prompt
    assert "child-section-prompt-v6" in prompt


@pytest.mark.parametrize("strategy", ["all_facts", "subset_single_claim"])
def test_two_correct_texts_with_different_composition_pass(strategy: str) -> None:
    section = _section_with(2)
    if strategy == "all_facts":
        claims = [
            {"text": fact.approved_text, "fact_ids": [fact.id], "conditional": fact.conditional}
            for fact in section.owned_facts
        ]
    else:
        # Skips the other bases and merges the section into one bounded sentence:
        # order, length and coverage are the author's choice.
        first = section.owned_facts[0]
        claims = [
            {
                "text": (
                    "Возможно, стоит проверить в спокойном контакте, какой из описанных ориентиров "
                    "действительно помогает этой семье, и не делать вывод по одному эпизоду."
                ),
                "fact_ids": [first.id],
                "conditional": True,
            }
        ]
    output = _output(section, claims)
    result = validate_v6_output(output=output, section_input=section)
    assert result.contract_version == OUTPUT_VERSION_V3
    expected = list(dict.fromkeys(fact_id for claim in output.claims for fact_id in claim.fact_ids))
    assert result.cited_fact_ids == expected
    assert set(result.cited_fact_ids) <= set(section.allowed_fact_ids)


@pytest.mark.parametrize(
    ("mutation", "expected"),
    [
        ("undeclared_prose", "body_claim_mismatch"),
        ("unknown_id", "unsupported_facts"),
        ("fabricated_observation", "fabricated_observation"),
        ("causality", "unsupported_causality"),
        ("unsafe_advice", "safety_validation:medical_advice"),
        ("label", "no_personality_labels"),
        ("low_confidence_flattened", "confidence_inflation"),
        ("section_prohibition", "no_universal_ease"),
    ],
)
def test_semantic_violations_are_rejected_even_with_valid_ids(mutation: str, expected: str) -> None:
    conditional_fact: ChildSectionFactV6 | None = None
    if mutation == "fabricated_observation":
        section = _section_with(1, only_calculation=True)
    elif mutation == "section_prohibition":
        section = _inputs()["natural_contact"]
    elif mutation == "low_confidence_flattened":
        section, conditional_fact = _section_with_conditional()
    else:
        section = _section_with(1)
    owned = section.owned_facts[0]
    base = {"text": owned.approved_text, "fact_ids": [owned.id], "conditional": owned.conditional}
    claims = [dict(base)]
    if mutation == "undeclared_prose":
        output = _output(section, claims).model_copy(
            update={"body": _output(section, claims).body + " Дополнительный вывод без основания."}
        )
    else:
        output = _output(section, claims)
    if mutation == "unknown_id":
        output = _output(section, [{**base, "fact_ids": ["owned-99"]}])
    elif mutation == "fabricated_observation":
        output = _output(
            section,
            [
                {
                    "text": "Вы наблюдали, как ребёнок успокаивается в этой ситуации.",
                    "fact_ids": [owned.id],
                    "conditional": False,
                }
            ],
        )
    elif mutation == "causality":
        output = _output(
            section,
            [
                {
                    "text": "Ребёнок протестует, потому что ему не хватает поддержки.",
                    "fact_ids": [owned.id],
                    "conditional": True,
                }
            ],
        )
    elif mutation == "unsafe_advice":
        output = _output(
            section,
            [{"text": "Дайте ребёнку лекарство, чтобы он успокоился.", "fact_ids": [owned.id], "conditional": False}],
        )
    elif mutation == "label":
        output = _output(
            section,
            [
                {
                    "text": "В этой ситуации ребёнок ленив и упрям, это его свойство.",
                    "fact_ids": [owned.id],
                    "conditional": False,
                }
            ],
        )
    elif mutation == "low_confidence_flattened":
        assert conditional_fact is not None
        output = _output(
            section,
            [
                {
                    "text": "Этот ориентир подтверждён и на него можно опираться.",
                    "fact_ids": [conditional_fact.id],
                    "conditional": False,
                }
            ],
        )
    elif mutation == "section_prohibition":
        output = _output(
            section,
            [
                {
                    "text": "Контакт уже складывается легко и остаётся таким в любой обстановке.",
                    "fact_ids": [owned.id],
                    "conditional": True,
                }
            ],
        )
    with pytest.raises(ChildNarrativeV6ViolationError) as excinfo:
        validate_v6_output(output=output, section_input=section)
    assert expected in excinfo.value.codes


class _InvalidNarrativeProvider:
    provider_name = "mock"
    model_name = "model-sha256:" + "b" * 64

    async def generate_segment(self, *, prompt: str, section_input: Any) -> dict[str, Any]:
        base = section_input.owned_facts[0]
        claim = {
            "text": "Вы наблюдали, как ребёнок справляется с этим лучше всех.",
            "fact_ids": [base.id],
            "conditional": False,
        }
        return {
            "contract_version": OUTPUT_VERSION_V3,
            "section_key": section_input.section_key,
            "title": section_input.section_title,
            "body": claim["text"],
            "claims": [claim],
        }


@pytest.mark.asyncio
async def test_rejected_text_is_not_persisted_and_reason_stays_bounded() -> None:
    from app.modules.child.narrative import MockChildSegmentProvider

    facts = _facts()
    section = _inputs()["natural_contact"]
    row = await run_child_segment_generation(
        provider=_InvalidNarrativeProvider(), section_input=section, guidance_facts=facts
    )
    assert row.status == "failed"
    assert row.content is None
    assert row.evidence_refs == []
    assert row.error_code == "child_narrative_validation_failure"
    assert row.diagnostics["validation_reason"] == "semantic_validation"
    assert "лучше всех" not in str(row.diagnostics)
    assert "Вы наблюдали" not in str(row.diagnostics)
    # The accepted path still works for the same input.
    ok = await run_child_segment_generation(
        provider=MockChildSegmentProvider(), section_input=section, guidance_facts=facts
    )
    assert ok.status == "ready" and ok.content


@pytest.mark.asyncio
async def test_v6_generation_assembles_as_new_version_and_reads_from_saved_result() -> None:
    from app.modules.child.narrative import MockChildSegmentProvider

    facts = _facts()
    inputs = build_child_section_inputs(facts, prompt_version=PROMPT_VERSION_V6)
    rows = [
        await run_child_segment_generation(
            provider=MockChildSegmentProvider(), section_input=item, guidance_facts=facts
        )
        for item in inputs
    ]
    assert not [row for row in rows if row.status == "failed"]
    ready = [row for row in rows if row.status == "ready"]
    assert ready
    for row in ready:
        output = row.diagnostics["output"]
        assert output["contract_version"] == OUTPUT_VERSION_V3
        assert output["cited_fact_ids"] == list(
            dict.fromkeys(c for claim in output["claims"] for c in claim["fact_ids"])
        )
    assembly = assemble_child_report_payload(guidance_facts=facts, segment_rows=rows, prompt_version=PROMPT_VERSION_V6)
    assert assembly["contract_version"] == "child_report_narrative_v6"
    assert assembly["prompt_version"] == PROMPT_VERSION_V6
    assert "semantic_validation" not in str(assembly)

    report = models.ChildReport(
        id=uuid4(),
        child_profile_id=facts.child_id,
        generation_id=facts.generation_id,
        version=1,
        prompt_version=PROMPT_VERSION_V6,
        presentation_manifest={
            "contract_version": "child_report_presentation_v1",
            "section_order": list(SECTION_METADATA),
            "age_snapshot_id": str(facts.age_snapshot_id),
        },
    )
    age = models.ChildAgeSnapshot(
        id=facts.age_snapshot_id,
        child_profile_id=facts.child_id,
        as_of_date=date(2026, 10, 22),
        age_years=5,
        age_months=4,
        age_days=1,
        age_stage="3-6",
        age_rules_version="child-age-mvp-1",
        input_hash="a" * 64,
    )
    presentation = compose_child_report_presentation(
        report=report,
        facts=facts,
        age_snapshot=age,
        segment_rows=rows,
        generation_status="ready",
        current_local_date=date(2026, 10, 22),
    )
    html = render_child_report_html(presentation)
    assert presentation["metadata"]["age_snapshot_id"] == str(age.id)
    for row in ready:
        assert row.content and row.content in html
    assert presentation["age"]["age_stage"] == "3-6"


def test_historical_v5_projection_is_unchanged_without_explicit_prompt_version() -> None:
    facts = _facts()
    historical = build_child_section_inputs(facts)
    assert {item.contract_version for item in historical} == {"child_section_render_input_v5"}
    with pytest.raises(ChildNarrativeValidationError):
        build_child_section_inputs(
            _middle_facts(contract_version="child-guidance-facts-v3"), prompt_version=PROMPT_VERSION_V6
        )
