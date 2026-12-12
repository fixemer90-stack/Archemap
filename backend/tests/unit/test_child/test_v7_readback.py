# ruff: noqa: RUF001
from __future__ import annotations

from datetime import date
from io import BytesIO
from typing import Any
from uuid import UUID, uuid4

import pytest
from pypdf import PdfReader
from tests.unit.test_child.test_content_v2 import _middle_facts

from app.modules.child import assembly, models
from app.modules.child.guidance_facts import ChildGuidanceFacts
from app.modules.child.narrative import (
    ChildNarrativeValidationError,
    ChildSectionRenderInput,
    DisabledChildSegmentProvider,
    MockChildSegmentProvider,
    _stable_hash,
    build_child_section_inputs,
    run_child_segment_generation,
)
from app.modules.child.pdf import render_child_report_html, render_child_report_pdf
from app.modules.child.presentation import compose_child_report_presentation
from app.modules.child.prompts.v1 import SECTION_METADATA
from app.modules.child.repository import ChildLineageMismatchError

VERSION = "child-section-prompt-v7"


def _present(
    facts: ChildGuidanceFacts, rows: list[models.ChildSegmentGeneration], retry: UUID | None = None
) -> dict[str, Any]:
    report = models.ChildReport(
        id=uuid4(),
        child_profile_id=facts.child_id,
        generation_id=facts.generation_id,
        version=facts.core_report_version,
        prompt_version=VERSION,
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
        age_stage=facts.age_stage,
    )
    return compose_child_report_presentation(
        report=report,
        facts=facts,
        age_snapshot=age,
        segment_rows=rows,
        generation_status="narrative_failed",
        current_local_date=age.as_of_date,
        artifact_generation_id=retry,
    )


def test_unfinished_synthesis_keeps_only_deterministic_preview() -> None:
    facts = _middle_facts(contract_version="child-guidance-facts-v4")
    assert assembly.verified_pair_context(facts, []) is None
    result = assembly.assemble_child_report_payload(guidance_facts=facts, segment_rows=[], prompt_version=VERSION)
    assert result["contract_version"] == "child_report_narrative_v7"
    assert result["status"] == "partial"
    assert result["missing_sections"] == list(SECTION_METADATA)
    presentation = _present(facts, [])
    assert any(section["actions"] for section in presentation["sections"])
    assert not any(section["body"] for section in presentation["sections"])
    assert "pair_synthesis" not in render_child_report_html(presentation)


BODY = "А если иначе?\r\n\r\nДать время.\nИли дать выбор?"


def test_pdf_preserves_paragraphs_and_single_line_breaks_safely() -> None:
    presentation = _present(_middle_facts(contract_version="child-guidance-facts-v4"), [])
    presentation["sections"][0]["body"] = BODY + " <пример>"
    html = render_child_report_html(presentation)
    assert "<p>А если иначе?</p><p>Дать время.<br>Или дать выбор? &lt;пример&gt;</p>" in html


class _Prose(MockChildSegmentProvider):
    async def generate_segment(self, *, prompt: str, section_input: ChildSectionRenderInput) -> dict[str, Any]:
        return {"contract_version": "child_segment_output_v4", "section_key": section_input.section_key, "body": BODY}


async def _pair(facts: ChildGuidanceFacts, *, disabled: bool = False) -> models.ChildSegmentGeneration:
    from app.modules.child.narrative_v7 import build_pair_input

    row = await run_child_segment_generation(
        provider=DisabledChildSegmentProvider() if disabled else MockChildSegmentProvider(),
        section_input=build_pair_input(facts),
        guidance_facts=facts,
    )
    row.id = uuid4()
    row.lifecycle_token = uuid4()
    return row


@pytest.mark.asyncio
async def test_failed_synthesis_is_private_and_does_not_authorize_prose() -> None:
    facts = _middle_facts(contract_version="child-guidance-facts-v4")
    pair = await _pair(facts, disabled=True)
    assert pair.status == "failed"
    assert assembly.verified_pair_context(facts, [pair]) is None
    result = assembly.assemble_child_report_payload(guidance_facts=facts, segment_rows=[pair], prompt_version=VERSION)
    assert result["status"] == "partial"
    assert result["missing_sections"] == list(SECTION_METADATA)
    assert "pair_synthesis" not in str(result)
    assert not any(section["body"] for section in _present(facts, [pair])["sections"])
    pair.content = BODY
    with pytest.raises(ChildLineageMismatchError):
        _present(facts, [pair])


@pytest.mark.asyncio
async def test_retry_chapters_read_only_against_verified_synthesis_in_manifest_order() -> None:
    facts = _middle_facts(contract_version="child-guidance-facts-v4")
    pair = await _pair(facts)
    context = assembly.verified_pair_context(facts, [pair])
    assert context and context == pair.content
    chapters = [
        item
        for item in build_child_section_inputs(facts, prompt_version=VERSION, pair_context=context)
        if item.owned_facts
    ]
    retry = uuid4()
    retry_context = assembly.verified_pair_context(facts, [pair], artifact_generation_id=retry)
    assert retry_context == context
    rows = [
        await run_child_segment_generation(
            provider=_Prose() if idx == 0 else MockChildSegmentProvider(),
            section_input=item,
            guidance_facts=facts,
            artifact_generation_id=retry if idx == 0 else None,
            pair_context=retry_context if idx == 0 else context,
        )
        for idx, item in enumerate(chapters[:2])
    ]
    assert [row.status for row in rows] == ["ready", "ready"]
    for row in rows:
        row.id = uuid4()
        row.lifecycle_token = uuid4()
    reversed_rows = [rows[1], pair, rows[0]]
    result = assembly.assemble_child_report_payload(
        guidance_facts=facts, segment_rows=reversed_rows, prompt_version=VERSION, artifact_generation_id=retry
    )
    assert result["status"] == "partial"
    assert [item["section_key"] for item in result["sections"]] == [item.section_key for item in chapters[:2]]
    assert "claims" not in result["sections"][0]
    assert "pair_synthesis" not in str(result)
    view = _present(facts, reversed_rows, retry)
    assert [item["body"] for item in view["sections"] if item["body"]] == [BODY, rows[1].content]
    assert context not in str(view)
    html = render_child_report_html(view)
    assert "<p>А если иначе?</p><p>Дать время.<br>Или дать выбор?</p>" in html
    assert context not in html
    pdf = PdfReader(BytesIO(render_child_report_pdf(view)))
    pdf_text = "\n".join(page.extract_text() for page in pdf.pages)
    assert "А если иначе?\nДать время.\nИли дать выбор?" in pdf_text
    assert context not in pdf_text
    with pytest.raises(ChildLineageMismatchError):
        _present(facts, rows, retry)
    with pytest.raises(ChildNarrativeValidationError):
        assembly.verified_pair_context(facts, [pair, pair])
    pair.diagnostics["prompt_hash"] = "0" * 64
    with pytest.raises(ChildLineageMismatchError):
        _present(facts, reversed_rows, retry)


@pytest.mark.asyncio
async def test_synthesis_rejects_resealed_server_fields_and_wrong_lineage() -> None:
    facts = _middle_facts(contract_version="child-guidance-facts-v4")
    pair = await _pair(facts)
    retry = uuid4()
    pair.generation_id = retry
    with pytest.raises(ChildNarrativeValidationError):
        assembly.verified_pair_context(facts, [pair])
    assert assembly.verified_pair_context(facts, [pair], artifact_generation_id=retry) == pair.content
    pair.diagnostics["output"]["title"] = "Другая тема"
    pair.diagnostics["output_hash"] = _stable_hash(pair.diagnostics["output"])
    with pytest.raises(ChildLineageMismatchError):
        _present(facts, [pair], retry)


@pytest.mark.asyncio
async def test_ready_synthesis_requires_real_attempt_and_no_failure_marker() -> None:
    facts = _middle_facts(contract_version="child-guidance-facts-v4")
    pair = await _pair(facts)
    pair.error_code = "child_narrative_provider_outcome_unknown"
    with pytest.raises(ChildNarrativeValidationError):
        assembly.verified_pair_context(facts, [pair])
    pair.error_code = None
    pair.diagnostics["attempts"] = False
    with pytest.raises(ChildNarrativeValidationError):
        assembly.verified_pair_context(facts, [pair])


@pytest.mark.asyncio
async def test_original_v7_synthesis_stays_readable_after_prompt_revision() -> None:
    from app.modules.child.narrative_v7 import build_pair_input, build_prompt_v7

    facts = _middle_facts(contract_version="child-guidance-facts-v4")
    pair = await _pair(facts)
    original = "5d338c80135b1e2299e7506de1237ba67e1d4648fc55eb475e0e1242348dab12"
    assert pair.content is not None
    assert pair.diagnostics["prompt_hash"] != original
    pair.diagnostics["prompt_hash"] = original
    assert assembly.verified_pair_context(facts, [pair]) == pair.content
    assert "методику" in build_prompt_v7(build_pair_input(facts))
    chapter = build_child_section_inputs(facts, prompt_version=VERSION, pair_context=pair.content)[1]
    prompt = build_prompt_v7(chapter)
    assert "взрослому" in prompt and "pair_context" in prompt and "абзац" in prompt
    assert chapter.section_key in prompt and pair.content not in prompt
