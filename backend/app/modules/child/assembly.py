"""Deterministic assembly of validated Child Report narrative sections."""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence
from typing import TYPE_CHECKING, Any
from uuid import UUID

from pydantic import ValidationError

from app.modules.child import models
from app.modules.child.guidance_facts import SOURCE_PROFILE_CONTRACT_VERSIONS, ChildGuidanceFacts
from app.modules.child.narrative import (
    _VALIDATION_REASONS,
    CHILD_TEMPLATE_REJECTION,
    PAIR_INPUTS,
    PAIR_PROMPTS,
    ChildNarrativeValidationError,
    ChildSectionRenderInput,
    ChildSegmentOutput,
    ChildSegmentOutputV2,
    ChildTemplateRejectedError,
    DisabledChildSegmentProvider,
    _canonical_section_input,
    _error_type_is_valid,
    _model_name_is_valid,
    _provider_name_is_valid,
    _provider_usage_is_valid,
    _section_fact_id_map,
    _stable_hash,
    _validate_dispatch_templates,
    build_child_section_inputs,
    child_template_is_safe,
    prompt_version_for_input,
    provider_materials,
    validate_segment_output,
)
from app.modules.child.narrative_v7_context import VerifiedPairContext, _bind_verified_pair
from app.modules.child.prompts.v1 import SECTION_METADATA, build_child_section_prompt

if TYPE_CHECKING:
    from app.modules.child.narrative_v6 import ChildSegmentOutputV3
    from app.modules.child.narrative_v7 import ChildSegmentOutputV4

_USAGE_INPUT_VERSIONS = {
    "child_section_render_input_v3",
    "child_section_render_input_v4",
    "child_section_render_input_v5",
    "child_section_render_input_v6",
    "child_section_render_input_v7",
    "child_section_render_input_v8",
    "child_section_render_input_v9",
    "child_section_render_input_v10",
}
_OMISSION_DIAGNOSTIC_KEYS = {
    "provider",
    "model",
    "prompt_version",
    "retry_scope",
    "prompt_hash",
    "input_hash",
    "attempts",
    "reason",
}


def _historical_failed_input(
    *, row: models.ChildSegmentGeneration, reviewed: ChildSectionRenderInput, guidance_facts: ChildGuidanceFacts
) -> ChildSectionRenderInput:
    """Recognize a contentless pre-fix failure, not a second authority for prose."""
    diagnostics = row.diagnostics
    error_code = row.error_code
    if (
        type(diagnostics) is not dict
        or any(type(key) is not str for key in diagnostics)
        or type(row.status) is not str
        or row.status != "failed"
        or type(error_code) is not str
        or not reviewed.owned_facts
        or row.content is not None
        or type(row.evidence_refs) is not list
        or row.evidence_refs
        or type(diagnostics.get("attempts")) is not int
        or type(row.prompt_version) is not str
        or type(row.model) is not str
        or any(type(diagnostics.get(key)) is not str for key in ("prompt_version", "retry_scope", "error_type"))
    ):
        return reviewed

    keys = {"provider", "model", "prompt_version", "retry_scope", "prompt_hash", "input_hash", "attempts", "error_type"}
    has_usage = reviewed.contract_version in _USAGE_INPUT_VERSIONS
    if error_code == "child_narrative_disabled":
        # The old worker committed an intent even for the disabled adapter,
        # but made no provider call and recorded no usage.
        if (
            not isinstance(row.lifecycle_token, UUID)
            or diagnostics["attempts"] != 0
            or diagnostics["error_type"] != "provider_error"
            or diagnostics.get("provider") != "disabled"
            or row.model != DisabledChildSegmentProvider.model_name
        ):
            return reviewed
    elif diagnostics["attempts"] != 1 or diagnostics.get("provider") == "disabled":
        return reviewed
    elif error_code == "child_narrative_validation_failure":
        if not isinstance(row.lifecycle_token, UUID) or diagnostics["error_type"] != "validation_error":
            return reviewed
        if has_usage:
            reason = diagnostics.get("validation_reason")
            if type(reason) is not str or reason not in _VALIDATION_REASONS:
                return reviewed
            keys.update(("provider_usage", "validation_reason"))
    elif error_code == "child_narrative_provider_outcome_unknown":
        if not isinstance(row.lifecycle_token, UUID) or diagnostics["error_type"] != "provider_error":
            return reviewed
        if has_usage and "provider_usage" in diagnostics:
            keys.add("provider_usage")
    elif error_code == "child_narrative_provider_failure":
        # A known failure closed from retry_waiting clears the old lifecycle token.
        if row.lifecycle_token is not None or diagnostics["error_type"] != "provider_error":
            return reviewed
        if has_usage:
            keys.add("provider_usage")
    else:
        return reviewed
    if set(diagnostics) != keys:
        return reviewed

    # Never accept arbitrary digests: both must still match the exact server
    # projection and prompt that preflight now rejects for this section.
    producing = next(
        item
        for item in build_child_section_inputs(guidance_facts, prompt_version=prompt_version_for_input(reviewed))
        if item.section_key == reviewed.section_key
    )
    try:
        _validate_dispatch_templates(producing, guidance_facts=guidance_facts)
    except ChildTemplateRejectedError:
        return producing
    return reviewed


def _validate_omission_shape(*, row: models.ChildSegmentGeneration, section_input: ChildSectionRenderInput) -> None:
    diagnostics = row.diagnostics
    if (
        section_input.owned_facts
        or row.lifecycle_token is not None
        or row.content is not None
        or type(row.evidence_refs) is not list
        or row.evidence_refs
        or row.error_code is not None
        or type(diagnostics) is not dict
        or any(type(key) is not str for key in diagnostics)
        or set(diagnostics) != _OMISSION_DIAGNOSTIC_KEYS
        or type(row.prompt_version) is not str
        or type(row.model) is not str
        or any(type(diagnostics[key]) is not str for key in _OMISSION_DIAGNOSTIC_KEYS - {"attempts"})
        or type(diagnostics["attempts"]) is not int
        or diagnostics["attempts"] != 0
        or diagnostics["reason"] != "no_owned_facts"
    ):
        raise ChildNarrativeValidationError("invalid not-applicable segment")


def _historical_omission_input(
    *, reviewed: ChildSectionRenderInput, guidance_facts: ChildGuidanceFacts
) -> ChildSectionRenderInput:
    """Rebuild the pre-fix hash source for an already-verified omission shape."""
    producing = _canonical_section_input(
        guidance_facts=guidance_facts,
        section_key=reviewed.section_key,
        prompt_version=prompt_version_for_input(reviewed),
    )
    if not producing.owned_facts and any(
        not child_template_is_safe(candidate, approved, age_stage=guidance_facts.age_stage)
        for candidate, approved in zip(producing.reference_facts, reviewed.reference_facts, strict=True)
    ):
        # This projection can verify the two stored hashes only. It never
        # authorizes prose or a provider dispatch for this empty section.
        return producing
    return reviewed


def _historical_ready_input(
    *,
    row: models.ChildSegmentGeneration,
    reviewed: ChildSectionRenderInput,
    guidance_facts: ChildGuidanceFacts,
    validated_citations: Sequence[str],
) -> ChildSectionRenderInput:
    """Recover hashes for a stored success with only unused reference drift."""
    diagnostics = row.diagnostics
    keys = {
        "provider",
        "model",
        "prompt_version",
        "retry_scope",
        "prompt_hash",
        "input_hash",
        "attempts",
        "output",
        "output_hash",
    }
    if reviewed.contract_version in _USAGE_INPUT_VERSIONS:
        keys.add("provider_usage")
    if (
        type(diagnostics) is not dict
        or any(type(key) is not str for key in diagnostics)
        or set(diagnostics) != keys
        or row.error_code is not None
        or not isinstance(row.lifecycle_token, UUID)
        or type(row.prompt_version) is not str
        or type(row.model) is not str
        or diagnostics.get("provider") == "disabled"
        or any(type(diagnostics.get(key)) is not str for key in ("prompt_version", "retry_scope", "output_hash"))
        or type(diagnostics.get("attempts")) is not int
        or diagnostics["attempts"] != 1
    ):
        return reviewed
    producing = _canonical_section_input(
        guidance_facts=guidance_facts,
        section_key=reviewed.section_key,
        prompt_version=prompt_version_for_input(reviewed),
    )
    if (
        producing == reviewed
        or producing.model_dump(exclude={"reference_facts"}) != reviewed.model_dump(exclude={"reference_facts"})
        or [fact.id for fact in producing.reference_facts] != [fact.id for fact in reviewed.reference_facts]
    ):
        return reviewed
    rejected_references = {
        candidate.id
        for candidate, approved in zip(producing.reference_facts, reviewed.reference_facts, strict=True)
        if not child_template_is_safe(candidate, approved, age_stage=guidance_facts.age_stage)
    }
    if rejected_references and rejected_references.isdisjoint(validated_citations):
        return producing
    return reviewed


def _verify_generation_metadata(
    *,
    row: models.ChildSegmentGeneration,
    section_input: ChildSectionRenderInput,
    guidance_facts: ChildGuidanceFacts,
    historical_ready_citations: Sequence[str] | None = None,
) -> dict[str, str]:
    diagnostics = row.diagnostics
    if not isinstance(diagnostics, Mapping):
        raise ChildNarrativeValidationError("segment diagnostics are invalid")
    if type(row.status) is not str or row.status not in {"ready", "not_applicable", "failed"}:
        raise ChildNarrativeValidationError("invalid segment status")
    is_omission = row.status == "not_applicable"
    if is_omission:
        _validate_omission_shape(row=row, section_input=section_input)
    if (
        section_input.contract_version in _USAGE_INPUT_VERSIONS
        and (
            "provider_usage" in diagnostics
            or (
                row.status in {"ready", "failed"}
                and diagnostics.get("attempts") != 0
                # A recovered durable intent has no transport observations:
                # absence is unknown accounting, never measured zero usage.
                and not (row.status == "failed" and row.error_code == "child_narrative_provider_outcome_unknown")
            )
        )
        and not _provider_usage_is_valid(diagnostics.get("provider_usage"))
    ):
        raise ChildNarrativeValidationError("segment provider usage is invalid")
    provider = diagnostics.get("provider")
    model = diagnostics.get("model")
    expected_version = prompt_version_for_input(section_input)
    if row.prompt_version != expected_version or diagnostics.get("prompt_version") != expected_version:
        raise ChildNarrativeValidationError("segment prompt version mismatch")
    if not _provider_name_is_valid(provider):
        raise ChildNarrativeValidationError("segment provider metadata is missing")
    if not _model_name_is_valid(model) or model != row.model:
        raise ChildNarrativeValidationError("segment model metadata mismatch")
    if diagnostics.get("retry_scope") != section_input.retry_scope:
        raise ChildNarrativeValidationError("segment retry scope mismatch")

    def hashes(item: ChildSectionRenderInput) -> tuple[str, str]:
        return _stable_hash(provider_materials(item).model_dump(mode="json")), _stable_hash(
            {"prompt": build_child_section_prompt(item)}
        )

    input_hash, prompt_hash = diagnostics.get("input_hash"), diagnostics.get("prompt_hash")
    expected_hashes = hashes(section_input)
    if (
        section_input.contract_version not in PAIR_INPUTS
        and type(input_hash) is str
        and type(prompt_hash) is str
        and (input_hash, prompt_hash) != expected_hashes
    ):
        if is_omission:
            historical = _historical_omission_input(reviewed=section_input, guidance_facts=guidance_facts)
        elif row.status == "ready" and historical_ready_citations is not None:
            historical = _historical_ready_input(
                row=row,
                reviewed=section_input,
                guidance_facts=guidance_facts,
                validated_citations=historical_ready_citations,
            )
        else:
            historical = _historical_failed_input(row=row, reviewed=section_input, guidance_facts=guidance_facts)
        if historical is not section_input:
            expected_hashes = hashes(historical)
    expected_input, expected_prompt = expected_hashes
    if type(input_hash) is not str or input_hash != expected_input:
        raise ChildNarrativeValidationError("segment input hash mismatch")
    if section_input.contract_version == "child_section_render_input_v7" and prompt_hash != expected_prompt:
        from app.modules.child.narrative_v7 import original_prompt_v7

        expected_prompt = _stable_hash({"prompt": original_prompt_v7(section_input)})
    if type(prompt_hash) is not str or prompt_hash != expected_prompt:
        raise ChildNarrativeValidationError("segment prompt hash mismatch")
    return {"provider": provider, "model": model, "prompt_version": row.prompt_version}


def _validate_ready_output(
    *,
    row: models.ChildSegmentGeneration,
    section_input: ChildSectionRenderInput,
    guidance_facts: ChildGuidanceFacts,
    pair_context: str | None = None,
) -> ChildSegmentOutput | ChildSegmentOutputV2 | ChildSegmentOutputV3 | ChildSegmentOutputV4:
    if not section_input.owned_facts:
        raise ChildNarrativeValidationError("empty section cannot be ready")
    if not isinstance(row.diagnostics, Mapping):
        raise ChildNarrativeValidationError("segment diagnostics are invalid")
    raw_output = row.diagnostics.get("output")
    if not isinstance(raw_output, dict):
        raise ChildNarrativeValidationError("ready segment lacks structured output")
    output_model: (
        type[ChildSegmentOutput] | type[ChildSegmentOutputV2] | type[ChildSegmentOutputV3] | type[ChildSegmentOutputV4]
    )
    if section_input.contract_version in PAIR_INPUTS:
        from app.modules.child.narrative_v7 import ChildSegmentOutputV4

        attempts = row.diagnostics.get("attempts")
        if (
            row.error_code is not None
            or row.diagnostics.get("provider") == "disabled"
            or type(attempts) is not int
            or not 1 <= attempts <= section_input.maximum_attempts
            or "error_type" in row.diagnostics
        ):
            raise ChildNarrativeValidationError("invalid ready segment")
        output_model = ChildSegmentOutputV4
    elif section_input.contract_version == "child_section_render_input_v6":
        from app.modules.child.narrative_v6 import ChildSegmentOutputV3

        output_model = ChildSegmentOutputV3
    elif section_input.contract_version in {"child_section_render_input_v4", "child_section_render_input_v5"}:
        output_model = ChildSegmentOutputV2
    else:
        output_model = ChildSegmentOutput
    try:
        output = validate_segment_output(
            output=output_model.model_validate(raw_output),
            pair_context=pair_context,
            section_input=section_input,
            guidance_facts=guidance_facts,
        )
    except ValidationError as exc:
        raise ChildNarrativeValidationError("stored segment output schema is invalid") from exc
    if row.diagnostics.get("output_hash") != _stable_hash(output.model_dump(mode="json")):
        raise ChildNarrativeValidationError("segment output hash mismatch")
    fact_id_map = _section_fact_id_map(guidance_facts=guidance_facts, section_key=section_input.section_key)
    canonical_refs = [fact_id_map[reference] for reference in output.cited_fact_ids]
    if row.content != output.body or row.evidence_refs != canonical_refs:
        raise ChildNarrativeValidationError("persisted segment does not match validated output")
    return output


def assess_child_report_quality(
    *,
    sections: Sequence[Mapping[str, Any]],
    omitted_sections: Sequence[str],
    failed_sections: Sequence[str],
    missing_sections: Sequence[str],
    contract_version: str = "child_report_narrative_v3",
) -> dict[str, Any]:
    """Product coverage and exact semantic-rendering reuse, independent of job completion.

    This does not claim to detect every paraphrase. Repeated approved claims or
    bodies across sections are actionable duplication without a length heuristic.
    """
    owners: dict[str, set[str]] = {}
    for section in sections:
        key = str(section["section_key"])
        texts = [
            str(section["body"]),
            *[str(claim["text"]) for claim in section.get("claims", ()) if isinstance(claim, Mapping)],
        ]
        for text in texts:
            normalized = " ".join(text.casefold().replace("\u0451", "\u0435").split())
            if normalized:
                owners.setdefault(normalized, set()).add(key)
    repeated = set().union(*(keys for keys in owners.values() if len(keys) > 1))
    if contract_version in {
        "child_report_narrative_v3",
        "child_report_narrative_v4",
        "child_report_narrative_v5",
        "child_report_narrative_v6",
        "child_report_narrative_v7",
        "child_report_narrative_v8",
        "child_report_narrative_v9",
        "child_report_narrative_v10",
    }:
        from app.modules.child.content_quality import repeated_content_scopes

        repeated.update(repeated_content_scopes(sections))
    reasons = []
    if omitted_sections:
        reasons.append("insufficient_section_evidence")
    if repeated:
        reasons.append("repeated_section_content")
    if failed_sections or missing_sections:
        reasons.append("incomplete_narrative")
    return {
        "status": "limited" if reasons else "ready",
        "reason_codes": reasons,
        "omitted_sections": list(omitted_sections),
        "repeated_sections": [key for key in SECTION_METADATA if key in repeated],
    }


def _verify_failed_segment(
    segment_row: models.ChildSegmentGeneration, section_input: ChildSectionRenderInput, metadata: Mapping[str, str]
) -> None:
    failed_attempts = segment_row.diagnostics.get("attempts")
    disabled = segment_row.error_code == "child_narrative_disabled"
    valid_attempts = type(failed_attempts) is int and (
        (failed_attempts == 0 and metadata["provider"] == "disabled")
        if disabled
        else 1 <= failed_attempts <= section_input.maximum_attempts
    )
    if (
        segment_row.content is not None
        or segment_row.evidence_refs
        or segment_row.error_code
        not in {
            "child_narrative_disabled",
            "child_narrative_validation_failure",
            "child_narrative_provider_failure",
            "child_narrative_provider_outcome_unknown",
        }
        or not valid_attempts
        or not _error_type_is_valid(segment_row.diagnostics.get("error_type"))
        or "output" in segment_row.diagnostics
        or "output_hash" in segment_row.diagnostics
    ):
        raise ChildNarrativeValidationError("invalid failed segment")


def verified_pair_context(
    guidance_facts: ChildGuidanceFacts,
    segment_rows: Sequence[models.ChildSegmentGeneration],
    *,
    artifact_generation_id: UUID | None = None,
    prompt_version: str = "child-section-prompt-v7",
) -> VerifiedPairContext | None:
    """Only a verified internal result may condition the chapter projections."""
    pairs = [row for row in segment_rows if row.section_key == "pair_synthesis"]
    if not pairs:
        return None
    if len(pairs) != 1:
        raise ChildNarrativeValidationError("duplicate pair synthesis")
    row = pairs[0]
    if row.child_profile_id != guidance_facts.child_id or row.generation_id not in {
        guidance_facts.generation_id,
        artifact_generation_id or guidance_facts.generation_id,
    }:
        raise ChildNarrativeValidationError("pair synthesis lineage mismatch")
    if prompt_version not in PAIR_PROMPTS:
        raise ChildNarrativeValidationError("invalid synthesis version")
    pair_input = _canonical_section_input(
        guidance_facts=guidance_facts, section_key="pair_synthesis", prompt_version=prompt_version
    )
    metadata = _verify_generation_metadata(row=row, section_input=pair_input, guidance_facts=guidance_facts)
    if row.status == "failed":
        _verify_failed_segment(row, pair_input, metadata)
        return None
    if row.status != "ready":
        raise ChildNarrativeValidationError("invalid pair synthesis status")
    if not isinstance(row.id, UUID) or not isinstance(row.lifecycle_token, UUID) or type(row.content) is not str:
        raise ChildNarrativeValidationError("pair synthesis requires a saved provider result")
    output = _validate_ready_output(row=row, section_input=pair_input, guidance_facts=guidance_facts)
    return _bind_verified_pair(output.body, guidance_facts, artifact_generation_id, prompt_version)


def assemble_child_report_payload(
    *,
    guidance_facts: ChildGuidanceFacts,
    segment_rows: Sequence[models.ChildSegmentGeneration],
    artifact_generation_id: UUID | None = None,
    prompt_version: str | None = None,
    historical_ready_generation_ids: frozenset[UUID] = frozenset(),
) -> dict[str, Any]:
    """Assemble verified rows; opt into historical ready provenance only for stored generations."""

    context = None
    uses_pair = prompt_version in PAIR_PROMPTS
    if uses_pair:
        assert prompt_version is not None
        if guidance_facts.contract_version != "child-guidance-facts-v4":
            raise ChildNarrativeValidationError("invalid pair synthesis source version")
        context = verified_pair_context(
            guidance_facts, segment_rows, artifact_generation_id=artifact_generation_id, prompt_version=prompt_version
        )
        segment_rows = [row for row in segment_rows if row.section_key != "pair_synthesis"]
        if context is None and segment_rows:
            raise ChildNarrativeValidationError("chapters require verified pair synthesis")
        inputs = (
            build_child_section_inputs(guidance_facts, prompt_version=prompt_version, pinned=True, pair_context=context)
            if context is not None
            else []
        )
    else:
        inputs = build_child_section_inputs(guidance_facts, prompt_version=prompt_version, pinned=True)
    input_by_key = {item.section_key: item for item in inputs}
    output_generation_id = artifact_generation_id or guidance_facts.generation_id
    allowed_generation_ids = (
        {guidance_facts.generation_id}
        if artifact_generation_id is None
        else {guidance_facts.generation_id, artifact_generation_id}
    )
    row_by_key: dict[str, models.ChildSegmentGeneration] = {}
    for row in segment_rows:
        if row.child_profile_id != guidance_facts.child_id or row.generation_id not in allowed_generation_ids:
            raise ChildNarrativeValidationError("segment lineage mismatch")
        if row.section_key not in input_by_key:
            raise ChildNarrativeValidationError("unknown segment section")
        if row.section_key in row_by_key:
            raise ChildNarrativeValidationError("duplicate segment section")
        row_by_key[row.section_key] = row

    sections: list[dict[str, Any]] = []
    section_generations: list[dict[str, Any]] = []
    failed_sections: list[str] = []
    omitted_sections: list[str] = []
    missing_sections: list[str] = []
    for section_key in SECTION_METADATA:
        segment_row = row_by_key.get(section_key)
        if segment_row is None:
            missing_sections.append(section_key)
            continue
        section_input = input_by_key[section_key]
        if not uses_pair and segment_row.error_code == CHILD_TEMPLATE_REJECTION:
            diagnostics = segment_row.diagnostics
            if (
                not section_input.owned_facts
                or segment_row.status != "failed"
                or segment_row.lifecycle_token is not None
                or segment_row.prompt_version != prompt_version_for_input(section_input)
                or segment_row.model != "not-dispatched"
                or segment_row.content is not None
                or segment_row.evidence_refs != []
                or not isinstance(diagnostics, Mapping)
                or set(diagnostics) != {"attempts", "error_type", "input_hash"}
                or type(diagnostics["attempts"]) is not int
                or diagnostics["attempts"] != 0
                or diagnostics["error_type"] != "validation_error"
                or type(diagnostics["input_hash"]) is not str
                or not re.fullmatch(r"[0-9a-f]{64}", diagnostics["input_hash"])
            ):
                raise ChildNarrativeValidationError("invalid local Child template rejection")
            # The digest describes the rejected local input, not a provider request.
            # A template repair must not invalidate this immutable failure row.
            failed_sections.append(section_key)
            section_generations.append(
                {"section_key": section_key, "status": "failed", "prompt_version": segment_row.prompt_version}
            )
            continue
        ready_output = (
            _validate_ready_output(
                row=segment_row, section_input=section_input, guidance_facts=guidance_facts, pair_context=context
            )
            if type(segment_row.status) is str and segment_row.status == "ready"
            else None
        )
        metadata = _verify_generation_metadata(
            row=segment_row,
            section_input=section_input,
            guidance_facts=guidance_facts,
            historical_ready_citations=(
                ready_output.cited_fact_ids
                if ready_output is not None and segment_row.generation_id in historical_ready_generation_ids
                else None
            ),
        )
        if segment_row.status == "not_applicable":
            omitted_sections.append(section_key)
            section_generations.append({"section_key": section_key, "status": "not_applicable", **metadata})
            continue
        if segment_row.status == "failed":
            _verify_failed_segment(segment_row, section_input, metadata)
            failed_sections.append(section_key)
            section_generations.append({"section_key": section_key, "status": segment_row.status, **metadata})
            continue
        assert ready_output is not None
        sections.append(ready_output.model_dump(mode="json"))
        section_generations.append({"section_key": section_key, "status": "ready", **metadata})

    status = "ready" if not failed_sections and not missing_sections else "partial"
    current = guidance_facts.contract_version in SOURCE_PROFILE_CONTRACT_VERSIONS
    selected_prompt_version = prompt_version or prompt_version_for_input(inputs[0])
    narrative_version = {
        "child-section-prompt-v1": "child_report_narrative_v1",
        "child-section-prompt-v2": "child_report_narrative_v2",
        "child-section-prompt-v3": "child_report_narrative_v3",
        "child-section-prompt-v4": "child_report_narrative_v4",
        "child-section-prompt-v5": "child_report_narrative_v5",
        "child-section-prompt-v6": "child_report_narrative_v6",
        "child-section-prompt-v7": "child_report_narrative_v7",
        "child-section-prompt-v8": "child_report_narrative_v8",
        "child-section-prompt-v9": "child_report_narrative_v9",
        "child-section-prompt-v10": "child_report_narrative_v10",
    }[selected_prompt_version]
    return {
        **(
            {
                "quality": assess_child_report_quality(
                    sections=sections,
                    omitted_sections=omitted_sections,
                    failed_sections=failed_sections,
                    missing_sections=missing_sections,
                    contract_version=narrative_version,
                )
            }
            if current
            else {}
        ),
        "contract_version": narrative_version,
        "generation_id": str(output_generation_id),
        "source_generation_id": str(guidance_facts.generation_id),
        "child_id": str(guidance_facts.child_id),
        "age_snapshot_id": str(guidance_facts.age_snapshot_id),
        "core_report_version": guidance_facts.core_report_version,
        "prompt_version": selected_prompt_version,
        "status": status,
        "section_order": list(SECTION_METADATA),
        "sections": sections,
        "section_generations": section_generations,
        "failed_sections": failed_sections,
        "omitted_sections": omitted_sections,
        "missing_sections": missing_sections,
    }
