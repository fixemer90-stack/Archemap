"""E19-15.01: characterize legacy Career behavior, not the desired replacement."""

from uuid import NAMESPACE_URL, UUID, uuid5

import pytest

from app.modules.career.archetype_engine import match_archetypes
from app.modules.career.career_paths import build_career_paths
from app.modules.career.dimension_engine import score_career_dimensions
from app.modules.career.environment_engine import score_work_environment
from app.modules.career.interpretation_facts import CareerInterpretationFacts, build_interpretation_facts
from app.modules.career.narrative import (
    CareerNarrativeValidationError,
    MockCareerSegmentProvider,
    assemble_career_report_row,
    build_career_section_inputs,
    build_deterministic_career_report_row,
    build_segment_prompt,
    run_career_segment_generation,
    validate_segment_output,
)
from app.modules.career.narrative_schemas import CareerSegmentOutput
from app.modules.career.profile_resolver import resolve_career_profile
from app.modules.career.questionnaire import CareerQuestionnaireCompleted
from app.modules.career.role_matching import match_roles

from .test_dimension_engine import _golden_facts

_FAILED = {"work_style", "optimal_environment", "career_archetypes", "role_families"}
_CONTRADICTION = "contradiction:leadership_without_people_management"


def _build(*, goal: str = "Стать наставником", motivation: int = 1) -> CareerInterpretationFacts:
    natal = _golden_facts()
    dimensions = list(score_career_dimensions(natal))
    answers = CareerQuestionnaireCompleted(
        leadership_responsibility=4,
        people_management_motivation=motivation,
        autonomy_importance=4,
        risk_preference="stable",
        preferred_track="expert",
        current_activity="Аналитик",
        experience_years=5,
        change_goal=goal,
        collaboration_preference=3,
        current_constraints="Без переезда",
    )
    resolution = resolve_career_profile(dimensions=dimensions, answers=answers)
    environment = score_work_environment(dimensions=dimensions, resolution=resolution)
    roles = match_roles(dimensions=dimensions, resolution=resolution, environment=environment)
    return build_interpretation_facts(
        profile_id=UUID(int=2),
        chart_id=natal[0].chart_id,
        dimensions=dimensions,
        resolution=resolution,
        archetypes=match_archetypes(dimensions=dimensions, resolution=resolution),
        environment=environment,
        role_matches=roles,
        career_paths=build_career_paths(matches=roles, resolution=resolution),
        questionnaire_evidence={key: uuid5(NAMESPACE_URL, key) for key in answers.model_dump()},
        questionnaire_context={
            "current_activity": answers.current_activity,
            "change_goal": answers.change_goal,
            "current_constraints": answers.current_constraints,
        },
    )


def test_sun_sign_leaves_all_twelve_scores_unchanged_unlike_earth_balance() -> None:
    natal = _golden_facts()

    def scores() -> dict[str, float]:
        return {row.dimension.value: row.score for row in score_career_dimensions(natal)}

    baseline = scores()
    assert len(baseline) == 12
    sun = next(f for f in natal if f.fact_key == "placement:sun:leo:house_10")
    sun.fact_key = "placement:sun:pisces:house_10"
    assert scores() == baseline

    sun.fact_key = "placement:sun:leo:house_10"
    earth = next(f for f in natal if f.fact_key == "balance:element:earth")
    earth.weight = 0.1
    assert scores()["analytical_thinking"] < baseline["analytical_thinking"]


def test_change_goal_only_changes_role_and_path_prompts_not_recommendations() -> None:
    before = _build(goal="Стать наставником")
    after = _build(goal="Перейти в ремесло")
    assert before.role_matches == after.role_matches
    assert before.career_paths == after.career_paths
    assert [role.role_family_key for role in before.role_matches] == [
        "architecture",
        "consulting",
        "research",
        "analytics",
        "strategy",
        "operations",
        "product",
        "land_and_nature",
        "craft_and_manual_work",
        "performing_arts",
        "practical_technology",
        "word_and_media",
        "visual_arts",
        "care_and_service",
        "sales_and_field_work",
        "entrepreneurship",
        "management",
    ]
    assert [path.fact_key for path in before.career_paths] == [
        "path:0:architecture",
        "path:1:consulting",
        "path:2:research",
    ]
    original = {s.section_key: build_segment_prompt(s) for s in build_career_section_inputs(before)}
    updated = {s.section_key: build_segment_prompt(s) for s in build_career_section_inputs(after)}
    assert len(original) == 10
    assert original.keys() == updated.keys()
    assert {key for key in original if original[key] != updated[key]} == {"role_families", "career_paths"}


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("motivation", "status", "count", "failed"),
    [(1, "partial_failure", 6, _FAILED), (4, "ready", 10, set())],
)
async def test_management_motivation_changes_legacy_assembly(
    motivation: int, status: str, count: int, failed: set[str]
) -> None:
    facts = _build(motivation=motivation)
    generation_id = UUID(int=3)
    report = build_deterministic_career_report_row(
        facts=facts, generation_id=generation_id, idempotency_key="synthetic-key", version=1
    )
    segments = [
        await run_career_segment_generation(
            provider=MockCareerSegmentProvider(),
            section_input=section,
            career_profile_id=facts.profile_id,
            chart_id=facts.chart_id,
            generation_id=generation_id,
        )
        for section in build_career_section_inputs(facts)
    ]
    assert len(segments) == 10
    assert {s.section_key: s.error for s in segments if s.status == "failed"} == dict.fromkeys(
        failed, "career_validation_failure"
    )
    ready = {s.section_key for s in segments if s.status == "ready"}
    assert len(ready) == count
    result = assemble_career_report_row(report=report, segment_rows=segments)
    assert result.status == status
    sections = result.narrative_payload["sections"]
    assert len(sections) == count
    assert {s["section_key"] for s in sections} == ready


@pytest.mark.asyncio
async def test_optional_uncited_contradiction_still_requires_meaning_in_four_sections() -> None:
    sections = {s.section_key: s for s in build_career_section_inputs(_build(motivation=1))}
    for key in sorted(_FAILED):
        section = sections[key]
        assert _CONTRADICTION in {f["fact_key"] for f in section.reference_facts}
        assert _CONTRADICTION not in section.required_reference_fact_keys
        assert _CONTRADICTION not in section.owned_fact_keys
        raw = await MockCareerSegmentProvider().generate_segment(
            prompt=build_segment_prompt(section), section_input=section
        )
        output = CareerSegmentOutput.model_validate(raw)
        assert _CONTRADICTION not in output.cited_fact_keys
        with pytest.raises(CareerNarrativeValidationError) as exc:
            validate_segment_output(output=output, section_input=section)
        assert str(exc.value) == f"contradiction meaning is missing: {_CONTRADICTION}"
