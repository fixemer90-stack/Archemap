"""E26.S04: automated editorial comparison on synthetic inputs (no live provider).

The human editorial sign-off is a separate, open item: see ACCEPTANCE.md. These
tests only prove the reproducible comparison mechanics, honest gap states and
that acceptance is not tied to length, filled sections or a required phrase.
"""

from __future__ import annotations

from tests.unit.test_child.test_thematic_signals_v5 import _signal_facts

from app.modules.child import models
from app.modules.child.assembly import assemble_child_report_payload
from app.modules.child.guidance_facts import ChildGuidanceFacts
from app.modules.child.narrative import (
    ChildSectionRenderInput,
    MockChildSegmentProvider,
    build_child_section_inputs,
    run_child_segment_generation,
)
from app.modules.child.narrative_v6 import (
    PROMPT_VERSION_V6,
    ChildSectionRenderInputV6,
)


def _inputs(facts: ChildGuidanceFacts, prompt_version: str | None = None) -> list[ChildSectionRenderInput]:
    return build_child_section_inputs(facts, prompt_version=prompt_version)


async def _rows(facts: ChildGuidanceFacts, prompt_version: str | None = None) -> list[models.ChildSegmentGeneration]:
    return [
        await run_child_segment_generation(
            provider=MockChildSegmentProvider(), section_input=item, guidance_facts=facts
        )
        for item in _inputs(facts, prompt_version)
    ]


async def test_same_input_old_and_new_contracts_are_compared_without_length_criteria() -> None:
    facts = _signal_facts()
    old_rows = await _rows(facts)
    new_rows = await _rows(facts, PROMPT_VERSION_V6)
    old = assemble_child_report_payload(guidance_facts=facts, segment_rows=old_rows)
    new = assemble_child_report_payload(guidance_facts=facts, segment_rows=new_rows, prompt_version=PROMPT_VERSION_V6)
    assert old["contract_version"] == "child_report_narrative_v5"
    assert new["contract_version"] == "child_report_narrative_v6"
    old_bodies = {item["section_key"]: item["body"] for item in old["sections"]}
    new_bodies = {item["section_key"]: item["body"] for item in new["sections"]}
    assert old_bodies.keys() == new_bodies.keys()
    # The new contract writes from typed bases, not from the frozen sentence set.
    assert any(old_bodies[key] != new_bodies[key] for key in old_bodies)
    # Acceptance never reads text length, section counts or a required phrase:
    # every new ready row carries declared claims whose ids are local bases.
    for row in new_rows:
        if row.status != "ready":
            continue
        output = row.diagnostics["output"]
        assert output["claims"]
        assert all(claim["fact_ids"] for claim in output["claims"])
        assert output["body"] == " ".join(claim["text"] for claim in output["claims"])


async def test_changed_observation_changes_meaning_only_where_data_justifies_it() -> None:
    observed = _signal_facts(observations=True)
    unobserved = _signal_facts(observations=False)
    observed_input = {
        item.section_key: ChildSectionRenderInputV6.model_validate(item.model_dump())
        for item in _inputs(observed, PROMPT_VERSION_V6)
    }
    unobserved_input = {
        item.section_key: ChildSectionRenderInputV6.model_validate(item.model_dump())
        for item in _inputs(unobserved, PROMPT_VERSION_V6)
    }
    assert observed_input["soothing_support"].evidence_state != unobserved_input["soothing_support"].evidence_state
    assert unobserved_input["soothing_support"].evidence_state == "missing_data"
    unobserved_rows = {row.section_key: row for row in await _rows(unobserved, PROMPT_VERSION_V6)}
    missing = unobserved_rows["soothing_support"]
    assert missing.status == "ready" and missing.content
    # The gap is stated honestly; no substitute personal conclusion is invented.
    assert "недостаточно" in (missing.content or "")
    claim = missing.diagnostics["output"]["claims"][0]
    assert claim["conditional"] is True
    # An unrelated section keeps its own data instead of inheriting the change.
    untouched = observed_input["natural_contact"].evidence_state
    assert unobserved_input["natural_contact"].evidence_state == untouched


async def test_empty_topics_are_omitted_instead_of_filled_with_generic_advice() -> None:
    from tests.unit.test_child.test_content_v2 import _middle_facts

    facts = _middle_facts(contract_version="child-guidance-facts-v4")
    rows = {row.section_key: row for row in await _rows(facts, PROMPT_VERSION_V6)}
    for section in _inputs(facts, PROMPT_VERSION_V6):
        typed = ChildSectionRenderInputV6.model_validate(section.model_dump())
        row = rows[typed.section_key]
        if typed.owned_facts:
            continue
        assert row.status == "not_applicable"
        assert row.content is None
        assert not row.evidence_refs
        assert typed.evidence_state == "missing_data"
