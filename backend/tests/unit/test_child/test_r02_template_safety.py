from __future__ import annotations

import sys
from datetime import date
from io import BytesIO
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from pypdf import PdfReader
from sqlalchemy.sql import Select, Update
from tests.unit.test_child.test_child_safety_gates import _facts as _autonomy_facts
from tests.unit.test_child.test_content_v2 import _current_facts
from tests.unit.test_child.test_narrative_pipeline import _facts, _input

from app.modules.child import context_resolver, models, narrative, service
from app.modules.child.assembly import assemble_child_report_payload
from app.modules.child.guidance_facts import ChildGuidanceFacts
from app.modules.child.pdf import render_child_report_html, render_child_report_pdf
from app.modules.child.presentation import compose_child_report_presentation
from app.modules.child.prompts.v1 import SECTION_METADATA, build_child_section_prompt
from app.modules.child.repository import ChildGenerationClaim, ChildLineageMismatchError, ChildRepository

_ACTION = "adult_names_emotions_and_uses_playful_clear_limits"
_UNSAFE = "give the child a diagnosis of depression"
type LegacyReadyReport = tuple[
    ChildGuidanceFacts, list[models.ChildSegmentGeneration], narrative.ChildSectionRenderInput
]


class _PersistedUUID(UUID):
    """Like asyncpg's UUID, a valid UUID whose runtime type is not uuid.UUID."""


def _pdf_text(presentation: dict[str, Any]) -> str:
    pdf = PdfReader(BytesIO(render_child_report_pdf(presentation)))
    return " ".join(" ".join(page.extract_text() for page in pdf.pages).split())


@pytest.mark.asyncio
@pytest.mark.parametrize("fault", [None, "token", "missing_token", "attempts", "usage", "mixed_hash", "wrong_error"])
async def test_historical_disabled_failure_preserves_safe_report(
    monkeypatch: pytest.MonkeyPatch, fault: str | None
) -> None:
    facts = _current_facts(contract_version="child-guidance-facts-v3")
    provider = narrative.DisabledChildSegmentProvider()
    calls = AsyncMock(side_effect=AssertionError("disabled provider must not dispatch"))
    monkeypatch.setattr(provider, "generate_segment", calls)
    monkeypatch.setitem(narrative._ACTION_TEXT, _ACTION, _UNSAFE)
    producing = _input(facts, "current_age")
    with monkeypatch.context() as legacy:
        legacy.setattr(narrative, "_validate_dispatch_templates", lambda *a, **kw: None)
        row = await narrative.run_child_segment_generation(
            provider=provider, section_input=producing, guidance_facts=facts
        )
    row.lifecycle_token = _PersistedUUID(str(uuid4()))  # Persisted even when disabled.
    original = _input_hashes(producing)
    assert row.error_code == "child_narrative_disabled" and row.diagnostics["attempts"] == 0
    assert {key: row.diagnostics[key] for key in original} == original
    calls.assert_not_called()

    if fault == "token":
        row.lifecycle_token = "invalid"  # type: ignore[assignment]
    elif fault == "missing_token":
        row.lifecycle_token = None
    elif fault == "attempts":
        row.diagnostics["attempts"] = False
    elif fault == "usage":
        row.diagnostics["provider_usage"] = {}
    elif fault == "mixed_hash":
        pinned = narrative._canonical_section_input(guidance_facts=facts, section_key="current_age", pinned=True)
        row.diagnostics["prompt_hash"] = _input_hashes(pinned)["prompt_hash"]
    elif fault == "wrong_error":
        row.diagnostics["error_type"] = "validation_error"
    if fault is not None:
        with pytest.raises(narrative.ChildNarrativeValidationError):
            assemble_child_report_payload(guidance_facts=facts, segment_rows=[row])
        return

    # This neighbor is unaffected by the changed age template.
    neighbor = await narrative.run_child_segment_generation(
        provider=narrative.MockChildSegmentProvider(), section_input=_input(facts, "parent_style"), guidance_facts=facts
    )
    assert neighbor.status == "ready" and neighbor.content
    report, age = _historical_readback_models(facts, row.prompt_version)
    presentation = compose_child_report_presentation(
        report=report,
        facts=facts,
        age_snapshot=age,
        segment_rows=[row, neighbor],
        generation_status="narrative_failed",
        current_local_date=age.as_of_date,
    )
    sections = {section["key"]: section for section in presentation["sections"]}
    assert sections["current_age"]["status"] == "failed"
    assert sections["current_age"]["body"] is None and not sections["current_age"]["actions"]
    html, pdf = render_child_report_html(presentation), _pdf_text(presentation)
    assert _UNSAFE not in str(presentation) and _UNSAFE not in html and _UNSAFE not in pdf
    assert neighbor.content in html and " ".join(neighbor.content.split()) in pdf
    assert {key: row.diagnostics[key] for key in original} == original


@pytest.mark.asyncio
@pytest.mark.parametrize("template", [_UNSAFE, "choose an unreviewed alternate routine"])
async def test_canonical_template_is_not_dispatched_or_rendered(monkeypatch: pytest.MonkeyPatch, template: str) -> None:
    facts = _facts()
    provider = narrative.MockChildSegmentProvider()
    original = provider.generate_segment
    provider_call = AsyncMock(side_effect=original)
    monkeypatch.setattr(provider, "generate_segment", provider_call)
    neighbor = await narrative.run_child_segment_generation(
        provider=provider, section_input=_input(facts), guidance_facts=facts
    )
    assert neighbor.status == "ready"
    original_age_row = await narrative.run_child_segment_generation(
        provider=provider, section_input=_input(facts, "current_age"), guidance_facts=facts
    )
    assert original_age_row.status == "ready"
    provider_call.reset_mock()

    report = models.ChildReport(
        id=uuid4(),
        child_profile_id=facts.child_id,
        generation_id=facts.generation_id,
        version=facts.core_report_version,
        prompt_version=narrative.CHILD_PROMPT_VERSION,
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
    )

    def readback(status: str, rows: list[models.ChildSegmentGeneration]) -> dict[str, Any]:
        return compose_child_report_presentation(
            report=report,
            facts=facts,
            age_snapshot=age,
            segment_rows=rows,
            generation_status=status,
            current_local_date=age.as_of_date,
        )

    monkeypatch.setitem(narrative._ACTION_TEXT, _ACTION, template)
    historical = readback("ready", [original_age_row, neighbor])
    historical_age = next(item for item in historical["sections"] if item["key"] == "current_age")
    assert historical_age["body"] == original_age_row.content and historical_age["actions"] == []
    row = await narrative.run_child_segment_generation(
        provider=provider, section_input=_input(facts, "current_age"), guidance_facts=facts
    )
    provider_call.assert_not_called()
    assert row.status == "failed"
    assert row.diagnostics["attempts"] == 0
    assert row.lifecycle_token is None and row.content is None and row.evidence_refs == []
    assert not {"output", "output_hash", "prompt_hash", "provider_usage"}.intersection(row.diagnostics)
    assert template not in str(row.diagnostics)

    for status, rows in [("deterministic_ready", []), ("narrative_failed", [row, neighbor])]:
        presentation = readback(status, rows)
        sections = {section["key"]: section for section in presentation["sections"]}
        assert sections["current_age"]["body"] is None
        assert template not in str(sections["current_age"]["actions"])
        assert sections["natural_contact"]["body"] or sections["natural_contact"]["actions"]
        html = render_child_report_html(presentation)
        assert template not in html
        assert (sections["natural_contact"]["body"] or sections["natural_contact"]["actions"][0]) in html
        pdf_text = _pdf_text(presentation)
        assert template not in pdf_text
        assert (
            " ".join((sections["natural_contact"]["body"] or sections["natural_contact"]["actions"][0]).split())
            in pdf_text
        )

    monkeypatch.undo()
    assembled = assemble_child_report_payload(guidance_facts=facts, segment_rows=[row, neighbor])
    assert assembled["failed_sections"] == ["current_age"]
    assert assembled["sections"][0]["body"] == neighbor.content


@pytest.mark.parametrize("substitute_age_action", [False, True])
def test_new_age_guidance_checks_its_own_pinned_age_template(
    monkeypatch: pytest.MonkeyPatch, substitute_age_action: bool
) -> None:
    facts = _facts()
    report = models.ChildReport(
        id=uuid4(),
        child_profile_id=facts.child_id,
        generation_id=facts.generation_id,
        version=1,
        prompt_version=narrative.CHILD_PROMPT_VERSION,
        presentation_manifest={
            "contract_version": "child_report_presentation_v1",
            "section_order": list(SECTION_METADATA),
            "age_snapshot_id": str(facts.age_snapshot_id),
        },
    )
    age = models.ChildAgeSnapshot(
        id=uuid4(),
        child_profile_id=facts.child_id,
        age_stage="6-9",
        as_of_date=date(2027, 10, 22),
        age_years=6,
        age_months=4,
        age_days=1,
    )
    guidance = models.ChildReportAgeGuidance(
        report_id=report.id,
        child_profile_id=facts.child_id,
        age_snapshot_id=age.id,
        status="age_update_ready",
        version=1,
    )

    def read_actions() -> list[str]:
        output = compose_child_report_presentation(
            report=report,
            facts=facts,
            age_snapshot=age,
            age_guidance=guidance,
            segment_rows=[],
            generation_status="deterministic_ready",
            current_local_date=age.as_of_date,
        )
        return list(next(item["actions"] for item in output["sections"] if item["key"] == "current_age"))

    assert read_actions()
    if substitute_age_action:
        monkeypatch.setitem(context_resolver._AGE_ACTIONS, "6-9", _ACTION)
    else:
        monkeypatch.setitem(
            narrative._ACTION_TEXT, "adult_explains_rules_and_supports_practice_after_mistakes", _UNSAFE
        )
    assert not read_actions()


@pytest.mark.asyncio
@pytest.mark.parametrize("retry", [False, True])
@pytest.mark.parametrize(
    ("previous_status", "historical_unsafe"),
    [
        (None, False),
        ("retry_waiting", False),
        ("in_progress", False),
        ("failed", True),
        ("in_progress", True),
        ("retry_waiting", True),
    ],
)
async def test_worker_does_not_create_intent_for_rejected_template(
    monkeypatch: pytest.MonkeyPatch, retry: bool, previous_status: str | None, historical_unsafe: bool
) -> None:
    facts = _facts()
    source_id = facts.generation_id
    target_id = uuid4() if retry else source_id
    report = models.ChildReport(
        id=uuid4(),
        child_profile_id=facts.child_id,
        generation_id=source_id,
        version=1,
        prompt_version=narrative.CHILD_PROMPT_VERSION,
        status="deterministic_ready",
        presentation_manifest={
            "contract_version": "child_report_presentation_v1",
            "section_order": list(SECTION_METADATA),
            "age_snapshot_id": str(facts.age_snapshot_id),
        },
    )
    provider = narrative.MockChildSegmentProvider()
    source_rows = []
    pins: list[dict[str, Any]] = []
    if retry:
        source_rows = [
            await narrative.run_child_segment_generation(provider=provider, section_input=item, guidance_facts=facts)
            for item in narrative.build_child_section_inputs(facts)
        ]
        for row in source_rows:
            row.id = uuid4()
        age_row = next(row for row in source_rows if row.section_key == "current_age")
        age_row.status = "failed"
        age_row.error_code = "child_narrative_validation_failure"
        age_row.content = None
        age_row.evidence_refs = []
        age_row.diagnostics.pop("output")
        age_row.diagnostics.pop("output_hash")
        age_row.diagnostics["error_type"] = "validation_error"
        pin = service._source_segment_pin(age_row)
        pins.append(pin | {"pin_hash": service._source_segment_pin_hash(pin)})
    payload_row = models.ChildGuidanceFacts(id=uuid4(), payload=facts.to_payload(), evidence_registry={})
    operation_payload = (
        {
            "source_generation_id": str(source_id),
            "source_report_id": str(report.id),
            "source_report_version": report.version,
            "guidance_facts_id": str(payload_row.id),
            "guidance_contract_version": facts.contract_version,
            "guidance_input_hash": service._guidance_facts_input_hash(payload_row),
            "failed_section_pins": pins,
        }
        if retry
        else {}
    )
    claim = ChildGenerationClaim(
        generation=models.ChildGeneration(
            generation_id=target_id,
            owner_user_id=uuid4(),
            child_profile_id=facts.child_id,
            questionnaire_session_id=uuid4(),
            operation="narrative_retry" if retry else "full_report",
            report_id=None if retry else report.id,
            source_report_id=report.id if retry else None,
            operation_payload=operation_payload,
        ),
        claim_token=uuid4(),
    )
    saved: dict[str, models.ChildSegmentGeneration] = {}
    original_hashes: dict[str, str] = {}
    old_token = uuid4()
    if previous_status is not None:
        with monkeypatch.context() as legacy:
            if historical_unsafe:
                # Reconstruct the pre-fix write path, hashing the unsafe input
                # at creation rather than mutating an already reviewed intent.
                legacy.setitem(narrative._ACTION_TEXT, _ACTION, _UNSAFE)
                legacy.setattr(narrative, "_validate_dispatch_templates", lambda *a, **kw: None)
                assert _UNSAFE in _input(facts, "current_age").owned_facts[0].approved_text
            previous = narrative.build_child_segment_intent(
                provider=provider,
                section_input=_input(facts, "current_age"),
                guidance_facts=facts,
                lifecycle_token=old_token,
                artifact_generation_id=target_id,
            )
            original_hashes = {key: previous.diagnostics[key] for key in ("input_hash", "prompt_hash")}
            if previous_status == "failed":
                # This is the real validation-failure writer after a local mock
                # response, plus the token set by persist_terminal_segment.
                legacy.setattr(provider, "generate_segment", AsyncMock(return_value={}))
                previous = await narrative.run_child_segment_generation(
                    provider=provider,
                    section_input=_input(facts, "current_age"),
                    guidance_facts=facts,
                    artifact_generation_id=target_id,
                )
                previous.lifecycle_token = old_token
                assert previous.error_code == "child_narrative_validation_failure"
        assert previous.status == ("in_progress" if previous_status == "retry_waiting" else previous_status)
        if previous_status == "retry_waiting":
            previous.status = previous_status
            previous.error_code = "child_narrative_provider_failure"
            previous.diagnostics.update(attempts=1, error_type="provider_error")
        saved["current_age"] = previous

    async def list_rows(*, child_profile_id: UUID, generation_id: UUID) -> list[models.ChildSegmentGeneration]:
        return source_rows if retry and generation_id == source_id else list(saved.values())

    async def persist(*, row: models.ChildSegmentGeneration, claim_token: UUID | None) -> models.ChildSegmentGeneration:
        saved[row.section_key] = row
        row.lifecycle_token = claim_token
        return row

    session = MagicMock()
    session.scalar = AsyncMock(side_effect=[report, payload_row, None] if retry else [report])
    session.commit = AsyncMock()

    def fail_with_worker_exception() -> None:
        error = sys.exception()
        assert error is not None
        raise error

    session.rollback = AsyncMock(side_effect=fail_with_worker_exception)

    async def close_dispatch_sql(statement: Any) -> Any:
        row = saved["current_age"]
        params = statement.compile().params
        if isinstance(statement, Select):
            assert "FOR UPDATE" in str(statement) and claim.claim_token in params.values()
            return target_id
        assert isinstance(statement, Update)
        assert row.lifecycle_token in params.values() and row.status in params.values()
        for field in ("status", "lifecycle_token", "error_code", "diagnostics"):
            setattr(row, field, params[field])
        return row.section_key

    recovery_session = MagicMock()
    recovery_session.scalar = AsyncMock(side_effect=close_dispatch_sql)
    recovery = ChildRepository(recovery_session)
    repo = SimpleNamespace(
        list_segment_generations=list_rows,
        claim_segment_intent=AsyncMock(return_value="claimed"),
        persist_terminal_segment=persist,
        close_segment_after_template_rejection=recovery.close_segment_after_template_rejection,
        heartbeat_generation=AsyncMock(return_value=True),
        checkpoint_generation_assembly=AsyncMock(),
        publish_checkpointed_generation=AsyncMock(),
        release_generation_for_retry=AsyncMock(
            return_value=SimpleNamespace(status="unexpected_release", report_id=None)
        ),
    )
    monkeypatch.setattr(service, "ChildRepository", lambda session: repo)
    monkeypatch.setattr(
        service,
        "ChildGuidanceFactsRepository",
        lambda session: SimpleNamespace(load_domain_facts=AsyncMock(return_value=facts)),
    )
    recorded_calls = AsyncMock(side_effect=provider.generate_segment)
    monkeypatch.setattr(provider, "generate_segment", recorded_calls)
    monkeypatch.setitem(narrative._ACTION_TEXT, _ACTION, _UNSAFE)
    worker = service.run_claimed_narrative_retry if retry else service.run_claimed_full_generation
    result = await worker(session, claim=claim, provider=provider)

    assert "current_age" not in [call.kwargs["row"].section_key for call in repo.claim_segment_intent.call_args_list]
    assert "current_age" not in [call.kwargs["section_input"].section_key for call in recorded_calls.call_args_list]
    assert result.provider_calls == recorded_calls.call_count
    assert result.status == "narrative_failed"
    terminal = saved["current_age"]
    if previous_status is None:
        assert terminal.diagnostics["attempts"] == 0
        assert terminal.lifecycle_token is None
    else:
        assert terminal.diagnostics["attempts"] == 1
        assert {key: terminal.diagnostics[key] for key in original_hashes} == original_hashes
        expected_error = {
            "in_progress": "child_narrative_provider_outcome_unknown",
            "retry_waiting": "child_narrative_provider_failure",
            "failed": "child_narrative_validation_failure",
        }[previous_status]
        expected_token = {
            "in_progress": claim.claim_token,
            "retry_waiting": None,
            "failed": old_token,
        }[previous_status]
        assert terminal.error_code == expected_error
        assert terminal.lifecycle_token == expected_token
    assembly = repo.checkpoint_generation_assembly.call_args.kwargs["payload"]
    affected = {
        item.section_key
        for item in narrative.build_child_section_inputs(facts)
        if item.owned_facts
        and any(_UNSAFE in fact.approved_text for fact in (*item.owned_facts, *item.reference_facts))
    }
    assert set(assembly["failed_sections"]) == ({"current_age"} if retry else affected)
    assert not affected.intersection(call.kwargs["section_input"].section_key for call in recorded_calls.call_args_list)
    assert not affected.intersection(
        call.kwargs["row"].section_key for call in repo.claim_segment_intent.call_args_list
    )
    assert any(section["section_key"] == "natural_contact" for section in assembly["sections"])
    merged = {row.section_key: row for row in source_rows} | saved
    age = models.ChildAgeSnapshot(
        id=facts.age_snapshot_id,
        child_profile_id=facts.child_id,
        age_stage="3-6",
        as_of_date=date(2026, 10, 22),
        age_years=5,
        age_months=4,
        age_days=1,
    )
    presentation = compose_child_report_presentation(
        report=report,
        facts=facts,
        age_snapshot=age,
        segment_rows=list(merged.values()),
        generation_status=result.status,
        current_local_date=age.as_of_date,
        artifact_generation_id=target_id,
    )
    sections = {section["key"]: section for section in presentation["sections"]}
    assert sections["current_age"]["body"] is None and not sections["current_age"]["actions"]
    if not retry:
        assert all(sections[key]["body"] is None and not sections[key]["actions"] for key in affected)
    neighbor = sections["natural_contact"]["body"]
    assert neighbor and neighbor in render_child_report_html(presentation)
    if previous_status is None or historical_unsafe:
        pdf_text = _pdf_text(presentation)
        assert _UNSAFE not in pdf_text and " ".join(neighbor.split()) in pdf_text


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        (None, None),
        ("status", "ready"),
        ("status", "retry_waiting"),
        ("content", _UNSAFE),
        ("evidence_refs", ["untrusted"]),
        ("lifecycle_token", None),
        ("error_code", "child_narrative_provider_outcome_unknown"),
        ("diagnostics.attempts", True),
        ("diagnostics.attempts", 2),
        ("diagnostics.error_type", "provider_error"),
        ("diagnostics.output", {}),
        ("diagnostics.output_hash", "a" * 64),
        ("diagnostics.input_hash", "a" * 64),
        ("diagnostics.prompt_hash", "a" * 64),
        ("diagnostics.input_hash", "reviewed"),
        ("diagnostics.prompt_hash", "reviewed"),
        ("diagnostics.provider", "disabled"),
        ("diagnostics.model", "incorrect"),
        ("diagnostics.prompt_version", "child-section-prompt-v1"),
        ("diagnostics.retry_scope", "entire_report"),
        ("diagnostics.provider_usage", {}),
        ("diagnostics.validation_reason", "arbitrary text"),
    ],
)
async def test_historical_validation_failure_requires_exact_terminal_shape(
    monkeypatch: pytest.MonkeyPatch, field: str | None, value: Any
) -> None:
    facts = _current_facts(contract_version="child-guidance-facts-v3")
    provider = narrative.MockChildSegmentProvider()
    monkeypatch.setitem(narrative._ACTION_TEXT, _ACTION, _UNSAFE)
    with monkeypatch.context() as legacy:
        legacy.setattr(narrative, "_validate_dispatch_templates", lambda *a, **kw: None)
        legacy.setattr(provider, "generate_segment", AsyncMock(return_value={}))
        row = await narrative.run_child_segment_generation(
            provider=provider, section_input=_input(facts, "current_age"), guidance_facts=facts
        )
    row.lifecycle_token = uuid4()
    assert row.error_code == "child_narrative_validation_failure"
    assert row.diagnostics["validation_reason"] == "output_schema"
    assert narrative._provider_usage_is_valid(row.diagnostics["provider_usage"])
    if field is None:
        payload = assemble_child_report_payload(guidance_facts=facts, segment_rows=[row])
        assert payload["failed_sections"] == ["current_age"] and payload["sections"] == []
    else:
        if field.startswith("diagnostics."):
            key = field.split(".", 1)[1]
            pinned = narrative._canonical_section_input(guidance_facts=facts, section_key="current_age", pinned=True)
            row.diagnostics[key] = _input_hashes(pinned)[key] if value == "reviewed" else value
        else:
            setattr(row, field, value)
        with pytest.raises(narrative.ChildNarrativeValidationError):
            assemble_child_report_payload(guidance_facts=facts, segment_rows=[row])


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("field", "value"),
    [
        (None, None),
        ("status", "ready"),
        ("status", "failed"),
        ("content", _UNSAFE),
        ("evidence_refs", ["untrusted"]),
        ("evidence_refs", None),
        ("lifecycle_token", UUID(int=1)),
        ("error_code", "child_narrative_validation_failure"),
        ("diagnostics.attempts", False),
        ("diagnostics.attempts", 1),
        ("diagnostics.reason", "untrusted"),
        ("diagnostics.output", {}),
        ("diagnostics.output_hash", "a" * 64),
        ("diagnostics.input_hash", "a" * 64),
        ("diagnostics.prompt_hash", "a" * 64),
        ("diagnostics.provider", "untrusted"),
        ("diagnostics.model", "incorrect"),
        ("diagnostics.prompt_version", "child-section-prompt-v5"),
        ("diagnostics.retry_scope", "entire_report"),
        ("diagnostics.provider_usage", {}),
        ("diagnostics.error_type", "validation_error"),
    ],
)
async def test_complete_historical_report_verifies_reference_only_omission(
    monkeypatch: pytest.MonkeyPatch, field: str | None, value: Any
) -> None:
    facts = _facts()
    provider = narrative.MockChildSegmentProvider()
    original_generate = provider.generate_segment
    monkeypatch.setitem(narrative._ACTION_TEXT, _ACTION, _UNSAFE)
    producing = narrative.build_child_section_inputs(facts)
    affected = {
        item.section_key for item in producing if any(_UNSAFE in fact.approved_text for fact in item.owned_facts)
    }
    omitted_input = next(item for item in producing if item.section_key == "autonomy")
    assert not omitted_input.owned_facts
    assert any(_UNSAFE in item.approved_text for item in omitted_input.reference_facts)

    async def legacy_generate(**kwargs: Any) -> Any:
        if kwargs["section_input"].section_key in affected:
            return {}
        return await original_generate(**kwargs)

    with monkeypatch.context() as legacy:
        # Reproduce the old writer: no preflight and no pinned omission input.
        canonical = narrative._canonical_section_input

        def producing_input(**kwargs: Any) -> narrative.ChildSectionRenderInput:
            if kwargs["section_key"] == "autonomy":
                kwargs["pinned"] = False
            return canonical(**kwargs)

        legacy.setattr(narrative, "_canonical_section_input", producing_input)
        legacy.setattr(narrative, "_validate_dispatch_templates", lambda *a, **kw: None)
        provider_call = AsyncMock(side_effect=legacy_generate)
        legacy.setattr(provider, "generate_segment", provider_call)
        rows = [
            await narrative.run_child_segment_generation(provider=provider, section_input=item, guidance_facts=facts)
            for item in producing
        ]
        for item, row in zip(producing, rows, strict=True):
            if item.owned_facts:
                row.lifecycle_token = uuid4()  # Set by the terminal worker write.
    assert {row.section_key for row in rows} == set(SECTION_METADATA)
    assert {call.kwargs["section_input"].section_key for call in provider_call.call_args_list} == {
        item.section_key for item in producing if item.owned_facts
    }
    by_key = {row.section_key: row for row in rows}
    assert by_key["current_age"].error_code == "child_narrative_validation_failure"
    neighbor = by_key["natural_contact"]
    assert neighbor.status == "ready" and neighbor.content
    omitted = by_key["autonomy"]
    assert omitted.status == "not_applicable" and omitted.lifecycle_token is None
    original_hashes = {
        "input_hash": narrative._stable_hash(omitted_input.model_dump(mode="json")),
        "prompt_hash": narrative._stable_hash({"prompt": build_child_section_prompt(omitted_input)}),
    }
    assert {key: omitted.diagnostics[key] for key in original_hashes} == original_hashes

    if field is not None:
        if field.startswith("diagnostics."):
            omitted.diagnostics[field.split(".", 1)[1]] = value
        else:
            setattr(omitted, field, value)
        with pytest.raises(narrative.ChildNarrativeValidationError):
            assemble_child_report_payload(guidance_facts=facts, segment_rows=rows)
        return

    current_call = AsyncMock(side_effect=original_generate)
    monkeypatch.setattr(provider, "generate_segment", current_call)
    current_omission = await narrative.run_child_segment_generation(
        provider=provider, section_input=omitted_input, guidance_facts=facts
    )
    with pytest.raises(narrative.ChildNarrativeValidationError, match="non-empty section"):
        narrative.build_child_segment_intent(
            provider=provider, section_input=omitted_input, guidance_facts=facts, lifecycle_token=uuid4()
        )
    current_rows = [current_omission if row is omitted else row for row in rows]
    assert current_omission.status == "not_applicable"
    assert assemble_child_report_payload(guidance_facts=facts, segment_rows=current_rows)["missing_sections"] == []
    for key, original_hash in original_hashes.items():
        assert current_omission.diagnostics[key] != original_hash
        with monkeypatch.context() as mixed:
            mixed.setitem(omitted.diagnostics, key, current_omission.diagnostics[key])
            with pytest.raises(narrative.ChildNarrativeValidationError, match="hash mismatch"):
                assemble_child_report_payload(guidance_facts=facts, segment_rows=rows)

    payload = assemble_child_report_payload(guidance_facts=facts, segment_rows=rows)
    assert payload["status"] == "partial" and payload["missing_sections"] == []
    assert set(payload["failed_sections"]) == affected
    assert "autonomy" in payload["omitted_sections"]
    assert [(item["section_key"], item["body"]) for item in payload["sections"]] == [
        (row.section_key, row.content) for row in rows if row.status == "ready"
    ]
    assert {key: omitted.diagnostics[key] for key in original_hashes} == original_hashes
    report = models.ChildReport(
        id=uuid4(),
        child_profile_id=facts.child_id,
        generation_id=facts.generation_id,
        version=facts.core_report_version,
        prompt_version=omitted.prompt_version,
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
    )
    presentation = compose_child_report_presentation(
        report=report,
        facts=facts,
        age_snapshot=age,
        segment_rows=rows,
        generation_status="narrative_failed",
        current_local_date=age.as_of_date,
    )
    sections = {section["key"]: section for section in presentation["sections"]}
    for key in ("current_age", "autonomy"):
        assert sections[key]["body"] is None and not sections[key]["actions"]
    assert sections["natural_contact"]["body"] == neighbor.content
    html = render_child_report_html(presentation)
    pdf_text = _pdf_text(presentation)
    assert _UNSAFE not in str(presentation) and _UNSAFE not in html and _UNSAFE not in pdf_text
    assert neighbor.content in html and " ".join(neighbor.content.split()) in pdf_text
    current_call.assert_not_called()


@pytest.fixture
async def legacy_ready_report(
    monkeypatch: pytest.MonkeyPatch,
) -> LegacyReadyReport:
    facts = _autonomy_facts()
    provider = narrative.MockChildSegmentProvider()
    monkeypatch.setitem(narrative._ACTION_TEXT, _ACTION, _UNSAFE)
    inputs = narrative.build_child_section_inputs(facts)
    autonomy_input = next(item for item in inputs if item.section_key == "autonomy")
    rejected = [item.id for item in autonomy_input.reference_facts if _UNSAFE in item.approved_text]
    assert len(rejected) == 1 and autonomy_input.owned_facts
    assert all(_UNSAFE not in item.approved_text for item in autonomy_input.owned_facts)
    with monkeypatch.context() as legacy:
        # Restore the pre-fix writer's projection and output validation gates.
        canonical = narrative._canonical_section_input

        def producing_input(**kwargs: Any) -> narrative.ChildSectionRenderInput:
            kwargs["pinned"] = False
            return canonical(**kwargs)

        legacy.setattr(narrative, "_canonical_section_input", producing_input)
        legacy.setattr(narrative, "_validate_dispatch_templates", lambda *a, **kw: None)
        legacy.setattr(narrative, "validate_child_template_text", lambda *a, **kw: None)
        rows = [
            await narrative.run_child_segment_generation(provider=provider, section_input=item, guidance_facts=facts)
            for item in inputs
        ]
    for row in rows:
        row.id = uuid4()
        if row.status != "not_applicable":
            row.lifecycle_token = _PersistedUUID(str(uuid4()))
    assert {row.section_key for row in rows} == set(SECTION_METADATA)
    assert {row.status for row in rows} == {"ready", "failed", "not_applicable"}
    by_key = {row.section_key: row for row in rows}
    autonomy = by_key["autonomy"]
    assert autonomy.status == "ready" and autonomy.content
    assert autonomy.diagnostics["output"]["cited_fact_ids"] == [fact.id for fact in autonomy_input.owned_facts]
    assert by_key["current_age"].error_code == "child_narrative_validation_failure"
    assert by_key["natural_contact"].status == "ready"
    return facts, rows, autonomy_input


@pytest.mark.asyncio
async def test_complete_historical_report_keeps_ready_body_with_unsafe_unused_reference(
    legacy_ready_report: LegacyReadyReport,
) -> None:
    facts, rows, autonomy_input = legacy_ready_report
    by_key = {row.section_key: row for row in rows}
    autonomy = by_key["autonomy"]
    original = _input_hashes(autonomy_input)
    assert {key: autonomy.diagnostics[key] for key in original} == original

    report, age = _historical_readback_models(facts, autonomy.prompt_version)
    with pytest.raises(narrative.ChildNarrativeValidationError, match="hash mismatch"):
        # A new worker publication does not get the readback fallback by default.
        assemble_child_report_payload(guidance_facts=facts, segment_rows=rows)
    payload = assemble_child_report_payload(
        guidance_facts=facts, segment_rows=rows, historical_ready_generation_ids=frozenset({facts.generation_id})
    )
    assert payload["status"] == "partial" and payload["missing_sections"] == []
    assert {item["section_key"]: item["body"] for item in payload["sections"]} == {
        row.section_key: row.content for row in rows if row.status == "ready"
    }
    presentation = compose_child_report_presentation(
        report=report,
        facts=facts,
        age_snapshot=age,
        segment_rows=rows,
        generation_status="narrative_failed",
        current_local_date=age.as_of_date,
    )
    sections = {section["key"]: section for section in presentation["sections"]}
    assert sections["autonomy"]["status"] == "ready"
    assert sections["autonomy"]["body"] == autonomy.content and not sections["autonomy"]["actions"]
    assert sections["current_age"]["status"] == "failed" and sections["current_age"]["body"] is None
    html, pdf = render_child_report_html(presentation), _pdf_text(presentation)
    assert _UNSAFE not in str(presentation) and _UNSAFE not in html and _UNSAFE not in pdf
    for key in ("autonomy", "natural_contact"):
        body = by_key[key].content
        assert body and body in html and " ".join(body.split()) in pdf
    assert {key: autonomy.diagnostics[key] for key in original} == original


@pytest.mark.asyncio
async def test_historical_failed_section_with_only_reference_drift_keeps_exact_pair(
    legacy_ready_report: LegacyReadyReport, monkeypatch: pytest.MonkeyPatch
) -> None:
    facts, rows, autonomy_input = legacy_ready_report
    provider = narrative.MockChildSegmentProvider()
    with monkeypatch.context() as legacy:
        legacy.setattr(narrative, "_validate_dispatch_templates", lambda *a, **kw: None)
        legacy.setattr(provider, "generate_segment", AsyncMock(return_value={}))
        failed = await narrative.run_child_segment_generation(
            provider=provider, section_input=autonomy_input, guidance_facts=facts
        )
    failed.lifecycle_token = uuid4()
    assert failed.status == "failed" and failed.error_code == "child_narrative_validation_failure"
    assert failed.content is None and failed.evidence_refs == []
    original = _input_hashes(autonomy_input)
    assert {key: failed.diagnostics[key] for key in original} == original
    rows = [failed if row.section_key == "autonomy" else row for row in rows]
    report, age = _historical_readback_models(facts, failed.prompt_version)
    presentation = compose_child_report_presentation(
        report=report,
        facts=facts,
        age_snapshot=age,
        segment_rows=rows,
        generation_status="narrative_failed",
        current_local_date=age.as_of_date,
    )
    sections = {section["key"]: section for section in presentation["sections"]}
    assert sections["autonomy"]["status"] == "failed" and sections["autonomy"]["body"] is None
    assert sections["natural_contact"]["body"] and _UNSAFE not in str(presentation)
    pinned = narrative._canonical_section_input(guidance_facts=facts, section_key="autonomy", pinned=True)
    for key, reviewed_hash in _input_hashes(pinned).items():
        with monkeypatch.context() as mixed:
            mixed.setitem(failed.diagnostics, key, reviewed_hash)
            with pytest.raises(narrative.ChildNarrativeValidationError, match="hash mismatch"):
                assemble_child_report_payload(guidance_facts=facts, segment_rows=rows)


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("fault", "message"),
    [
        ("mixed_input", "hash mismatch"),
        ("mixed_prompt", "hash mismatch"),
        ("bad_input", "input hash mismatch"),
        ("bad_prompt", "prompt hash mismatch"),
        ("bad_output_hash", "output hash mismatch"),
        ("body", "body is not fully covered"),
        ("content", "does not match validated output"),
        ("evidence", "does not match validated output"),
        ("cite_unsafe_reference", "claim is not the approved fact rendering"),
        ("cite_repaired_reference", "input hash mismatch"),
        ("owned_template", "input hash mismatch"),
        ("unreconstructable", "input hash mismatch"),
        ("no_token", "input hash mismatch"),
        ("relabeled_failed", "input hash mismatch"),
        ("wrong_attempts", "input hash mismatch"),
    ],
)
async def test_historical_ready_pair_does_not_authorize_tampered_output(
    legacy_ready_report: LegacyReadyReport,
    monkeypatch: pytest.MonkeyPatch,
    fault: str,
    message: str,
) -> None:
    facts, rows, autonomy_input = legacy_ready_report
    row = next(item for item in rows if item.section_key == "autonomy")
    pinned = narrative._canonical_section_input(guidance_facts=facts, section_key="autonomy", pinned=True)
    output = row.diagnostics["output"]
    if fault in {"mixed_input", "mixed_prompt"}:
        key = fault.removeprefix("mixed_") + "_hash"
        row.diagnostics[key] = _input_hashes(pinned)[key]
    elif fault in {"bad_input", "bad_prompt", "bad_output_hash"}:
        key = fault.removeprefix("bad_").removesuffix("_hash") + "_hash"
        row.diagnostics[key] = "a" * 64
    elif fault == "body":
        output["body"] += " " + _UNSAFE
        row.content = output["body"]
        row.diagnostics["output_hash"] = narrative._stable_hash(output)
    elif fault == "content":
        row.content = _UNSAFE
    elif fault == "evidence":
        row.evidence_refs = []
    elif fault.startswith("cite_"):
        unsafe = next(fact for fact in autonomy_input.reference_facts if _UNSAFE in fact.approved_text)
        approved = next(fact for fact in pinned.reference_facts if fact.id == unsafe.id)
        fact = unsafe if fault == "cite_unsafe_reference" else approved
        output["claims"].append({"text": fact.approved_text, "fact_ids": [fact.id], "conditional": fact.conditional})
        output["body"] += " " + fact.approved_text
        output["cited_fact_ids"].append(fact.id)
        row.content = output["body"]
        row.evidence_refs = [
            narrative._section_fact_id_map(guidance_facts=facts, section_key="autonomy")[ref]
            for ref in output["cited_fact_ids"]
        ]
        row.diagnostics["output_hash"] = narrative._stable_hash(output)
        assert {key: row.diagnostics[key] for key in _input_hashes(autonomy_input)} == _input_hashes(autonomy_input)
    elif fault == "owned_template":
        monkeypatch.setitem(narrative._ACTION_TEXT, "adult_uses_nonautomatic_supportive_response", _UNSAFE)
        producing = _input(facts, "autonomy")
        assert any(_UNSAFE in fact.approved_text for fact in producing.owned_facts)
        row.diagnostics.update(_input_hashes(producing))
    elif fault == "unreconstructable":
        monkeypatch.setitem(narrative._ACTION_TEXT, _ACTION, "another unreviewed alternate routine")
    elif fault == "no_token":
        row.lifecycle_token = None
    elif fault == "relabeled_failed":
        row.status = "failed"
        row.error_code = "child_narrative_validation_failure"
        row.diagnostics["error_type"] = "validation_error"
    else:
        assert fault == "wrong_attempts"
        row.diagnostics["attempts"] = True

    with pytest.raises(narrative.ChildNarrativeValidationError, match=message):
        assemble_child_report_payload(
            guidance_facts=facts, segment_rows=[row], historical_ready_generation_ids=frozenset({facts.generation_id})
        )
    if fault in {"body", "cite_unsafe_reference", "cite_repaired_reference"}:
        report, age = _historical_readback_models(facts, row.prompt_version)
        with pytest.raises(ChildLineageMismatchError, match="failed validation"):
            compose_child_report_presentation(
                report=report,
                facts=facts,
                age_snapshot=age,
                segment_rows=rows,
                generation_status="narrative_failed",
                current_local_date=age.as_of_date,
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("candidate", ["retained_source", "retained_unknown", "bad_source", "retry_target"])
async def test_failed_only_worker_does_not_redispatch_or_trust_historical_ready_hashes(
    legacy_ready_report: LegacyReadyReport, monkeypatch: pytest.MonkeyPatch, candidate: str
) -> None:
    facts, source_rows, autonomy_input = legacy_ready_report
    by_key = {row.section_key: row for row in source_rows}
    ambiguous = None
    original_fence = None
    if candidate == "retained_unknown":
        legacy_provider = narrative.MockChildSegmentProvider()
        with monkeypatch.context() as legacy:
            legacy.setattr(narrative, "_validate_dispatch_templates", lambda *a, **kw: None)
            legacy.setattr(legacy_provider, "generate_segment", AsyncMock(side_effect=TimeoutError))
            ambiguous = await narrative.run_child_segment_generation(
                provider=legacy_provider, section_input=_input(facts, "current_age"), guidance_facts=facts
            )
        assert ambiguous.error_code == "child_narrative_provider_outcome_unknown"
        ambiguous.id = uuid4()
        ambiguous.lifecycle_token = _PersistedUUID(str(uuid4()))
        original_fence = (ambiguous.id, ambiguous.lifecycle_token, dict(ambiguous.diagnostics))
        source_rows = [ambiguous if row.section_key == "current_age" else row for row in source_rows]
        by_key["current_age"] = ambiguous
    old_ready = by_key["autonomy"]
    original_hashes = _input_hashes(autonomy_input)
    report, age = _historical_readback_models(facts, old_ready.prompt_version)
    facts_row = models.ChildGuidanceFacts(id=uuid4(), payload=facts.to_payload(), evidence_registry={})
    pins = [service._source_segment_pin(row) for row in source_rows if row.status == "failed"]
    target_id = uuid4()
    claim = ChildGenerationClaim(
        generation=models.ChildGeneration(
            generation_id=target_id,
            owner_user_id=uuid4(),
            child_profile_id=facts.child_id,
            questionnaire_session_id=uuid4(),
            operation="narrative_retry",
            source_report_id=report.id,
            operation_payload={
                "source_generation_id": str(facts.generation_id),
                "source_report_id": str(report.id),
                "source_report_version": report.version,
                "guidance_facts_id": str(facts_row.id),
                "guidance_contract_version": facts.contract_version,
                "guidance_input_hash": service._guidance_facts_input_hash(facts_row),
                "failed_section_pins": [pin | {"pin_hash": service._source_segment_pin_hash(pin)} for pin in pins],
            },
        ),
        claim_token=uuid4(),
    )
    saved: dict[str, models.ChildSegmentGeneration] = {}
    if candidate == "retry_target":
        saved["autonomy"] = models.ChildSegmentGeneration(
            child_profile_id=facts.child_id,
            generation_id=target_id,
            section_key="autonomy",
            status="ready",
            prompt_version=old_ready.prompt_version,
            model=old_ready.model,
            content=old_ready.content,
            evidence_refs=list(old_ready.evidence_refs),
            lifecycle_token=claim.claim_token,
            diagnostics=dict(old_ready.diagnostics),
        )
    elif candidate == "bad_source":
        old_ready.content = _UNSAFE

    async def list_rows(*, child_profile_id: UUID, generation_id: UUID) -> list[models.ChildSegmentGeneration]:
        assert child_profile_id == facts.child_id
        return source_rows if generation_id == facts.generation_id else list(saved.values())

    async def persist(*, row: models.ChildSegmentGeneration, claim_token: UUID | None) -> models.ChildSegmentGeneration:
        assert row.generation_id == target_id and claim_token is None
        saved[row.section_key] = row
        return row

    session = MagicMock()
    session.scalar = AsyncMock(side_effect=[report, facts_row, None])
    session.commit = AsyncMock()
    session.rollback = AsyncMock()
    repo = SimpleNamespace(
        list_segment_generations=list_rows,
        claim_segment_intent=AsyncMock(),
        persist_terminal_segment=persist,
        heartbeat_generation=AsyncMock(return_value=True),
        checkpoint_generation_assembly=AsyncMock(),
        publish_checkpointed_generation=AsyncMock(),
        release_generation_for_retry=AsyncMock(return_value=SimpleNamespace(status="narrative_failed")),
    )
    monkeypatch.setattr(service, "ChildRepository", lambda session: repo)
    monkeypatch.setattr(
        service,
        "ChildGuidanceFactsRepository",
        lambda session: SimpleNamespace(load_domain_facts=AsyncMock(return_value=facts)),
    )
    provider = narrative.MockChildSegmentProvider()
    provider_call = AsyncMock(side_effect=provider.generate_segment)
    monkeypatch.setattr(provider, "generate_segment", provider_call)
    result = await service.run_claimed_narrative_retry(session, claim=claim, provider=provider)
    assert result.status == "narrative_failed" and result.provider_calls == 0
    if ambiguous is not None:
        assert "current_age" not in saved
        assert (ambiguous.id, ambiguous.lifecycle_token, ambiguous.diagnostics) == original_fence
    else:
        assert saved["current_age"].error_code == narrative.CHILD_TEMPLATE_REJECTION
        assert saved["current_age"].diagnostics["attempts"] == 0
    provider_call.assert_not_called()
    repo.claim_segment_intent.assert_not_called()
    assert {key: old_ready.diagnostics[key] for key in original_hashes} == original_hashes

    if candidate in {"bad_source", "retry_target"}:
        repo.checkpoint_generation_assembly.assert_not_called()
        repo.publish_checkpointed_generation.assert_not_called()
        session.rollback.assert_awaited_once()
        return

    assert set(saved) == {
        row.section_key
        for row in source_rows
        if row.status == "failed" and row.error_code != "child_narrative_provider_outcome_unknown"
    }
    repo.release_generation_for_retry.assert_not_called()
    payload = repo.checkpoint_generation_assembly.call_args.kwargs["payload"]
    assert payload["status"] == "partial" and payload["missing_sections"] == []
    assert "current_age" in payload["failed_sections"]
    assert next(item["body"] for item in payload["sections"] if item["section_key"] == "autonomy") == old_ready.content
    repo.publish_checkpointed_generation.assert_awaited_once()
    presentation = compose_child_report_presentation(
        report=report,
        facts=facts,
        age_snapshot=age,
        segment_rows=list((by_key | saved).values()),
        generation_status=result.status,
        current_local_date=age.as_of_date,
        artifact_generation_id=target_id,
    )
    assert old_ready.content and old_ready.content in render_child_report_html(presentation)
    pdf = _pdf_text(presentation)
    assert _UNSAFE not in pdf and " ".join(old_ready.content.split()) in pdf


@pytest.mark.parametrize("status", ["generating_sections", "narrative_failed"])
def test_unpublished_retry_target_cannot_read_historical_ready_hashes(
    legacy_ready_report: LegacyReadyReport, status: str
) -> None:
    facts, rows, _ = legacy_ready_report
    original = next(row for row in rows if row.section_key == "autonomy")
    report, age = _historical_readback_models(facts, original.prompt_version)
    target_id = uuid4()
    target = models.ChildSegmentGeneration(
        child_profile_id=facts.child_id,
        generation_id=target_id,
        section_key=original.section_key,
        status="ready",
        prompt_version=original.prompt_version,
        model=original.model,
        content=original.content,
        evidence_refs=list(original.evidence_refs),
        lifecycle_token=uuid4(),
        diagnostics=dict(original.diagnostics),
    )
    selected_rows = [target if row is original else row for row in rows]

    def readback(assembly: models.ChildReportAssembly | None = None) -> dict[str, Any]:
        return compose_child_report_presentation(
            report=report,
            facts=facts,
            age_snapshot=age,
            segment_rows=selected_rows,
            generation_status=status,
            current_local_date=age.as_of_date,
            artifact_generation_id=target_id,
            published_assembly=assembly,
        )

    with pytest.raises(ChildLineageMismatchError, match="failed validation") as error:
        readback()
    assert str(error.value.__cause__) == "segment input hash mismatch"
    assembly = models.ChildReportAssembly(
        generation_id=target_id,
        child_profile_id=facts.child_id,
        report_id=uuid4(),
        source_generation_id=report.generation_id,
        status="narrative_failed",
    )
    with pytest.raises(ChildLineageMismatchError, match="failed validation"):
        readback(assembly)
    assembly.report_id = report.id
    if status == "narrative_failed":
        published = next(item for item in readback(assembly)["sections"] if item["key"] == "autonomy")
        assert published["body"] == original.content
    else:
        with pytest.raises(ChildLineageMismatchError, match="failed validation"):
            readback(assembly)
    # Do not ban valid progressive rows from these lifecycle states.
    approved = narrative._canonical_section_input(guidance_facts=facts, section_key="autonomy", pinned=True)
    target.diagnostics.update(_input_hashes(approved))
    section = next(item for item in readback()["sections"] if item["key"] == "autonomy")
    assert section["body"] == original.content


def _input_hashes(section_input: narrative.ChildSectionRenderInput) -> dict[str, str]:
    return {
        "input_hash": narrative._stable_hash(section_input.model_dump(mode="json")),
        "prompt_hash": narrative._stable_hash({"prompt": build_child_section_prompt(section_input)}),
    }


def _historical_readback_models(
    facts: ChildGuidanceFacts, prompt_version: str
) -> tuple[models.ChildReport, models.ChildAgeSnapshot]:
    return (
        models.ChildReport(
            id=uuid4(),
            child_profile_id=facts.child_id,
            generation_id=facts.generation_id,
            version=facts.core_report_version,
            prompt_version=prompt_version,
            presentation_manifest={
                "contract_version": "child_report_presentation_v1",
                "section_order": list(SECTION_METADATA),
                "age_snapshot_id": str(facts.age_snapshot_id),
            },
        ),
        models.ChildAgeSnapshot(
            id=facts.age_snapshot_id,
            child_profile_id=facts.child_id,
            as_of_date=date(2026, 10, 20),
            age_years=5,
            age_months=4,
            age_days=1,
            age_stage="3-6",
        ),
    )
