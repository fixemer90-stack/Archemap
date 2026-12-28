"""API payload and queue helpers for Astrotype v2 report runtime."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any, Protocol, cast

from app.modules.astrotype_v2 import models
from app.modules.astrotype_v2.segment_errors import public_error_code
from app.modules.astrotype_v2.segment_validation import public_legacy_prose
from app.modules.profiles.models import PersonProfile

PROGRESS_CONTRACT_VERSION = "astrotype_v2_report_progress_v1"
REPORT_API_CONTRACT_VERSION = "astrotype_v2_report_api_v1"


class SupportsDelay(Protocol):
    """Queue task object exposing Celery-like delay."""

    def delay(self, **kwargs: str | bool) -> object:
        """Enqueue work and return a backend-specific task handle."""


@dataclass(frozen=True)
class EnqueuedGenerationResponse:
    """Accepted async generation response plus HTTP status metadata."""

    payload: dict[str, Any]
    status_code: int = 202


def build_generation_accepted_response(
    *,
    profile_id: uuid.UUID,
    user_id: uuid.UUID,
    generation_id: uuid.UUID,
    force: bool,
) -> dict[str, Any]:
    """Build multi-client response for queued v2 report generation."""

    generation_id_text = str(generation_id)
    return {
        "contract_version": "astrotype_v2_generation_job_v1",
        "generation_id": generation_id_text,
        "profile_id": str(profile_id),
        "user_id": str(user_id),
        "status": "queued",
        "force": force,
        "links": {
            "progress": f"/api/v1/astrotype-v2/reports/generations/{generation_id_text}",
        },
    }


def self_receipt(profile_id: uuid.UUID, report_id: uuid.UUID, generation_id: uuid.UUID | None = None) -> dict[str, Any]:
    root = "/api/v1/astrotype-v2/reports"
    result: dict[str, Any] = dict(
        contract_version="astrotype_v2_generation_job_v1",
        profile_id=str(profile_id),
        report_id=str(report_id),
        status="already_exists",
        links={"report": f"{root}/{report_id}"},
    )
    if generation_id:
        result.update(status="queued", generation_id=str(generation_id), narrative_version="self_v3")
        result["links"]["progress"] = f"{root}/generations/{generation_id}"
    return result


def enqueue_v2_report_generation(
    *,
    profile_id: uuid.UUID,
    user_id: uuid.UUID,
    queue: SupportsDelay,
    force: bool,
) -> EnqueuedGenerationResponse:
    """Enqueue v2 generation without running the long pipeline in the request."""

    generation_id = uuid.uuid4()
    payload = build_generation_accepted_response(
        profile_id=profile_id,
        user_id=user_id,
        generation_id=generation_id,
        force=force,
    )
    queue.delay(
        profile_id=str(profile_id),
        user_id=str(user_id),
        generation_id=payload["generation_id"],
        force=force,
    )
    return EnqueuedGenerationResponse(payload=payload)


def build_report_progress_v2(
    *,
    report: models.NatalReport,
    outline: models.ReportOutline | None,
    segments: list[models.ReportSegmentGeneration],
) -> dict[str, Any]:
    """Build segment-level progress for polling clients."""

    segment_items = [
        _segment_progress(segment, parent_status=report.status)
        for segment in _ordered_segments(outline=outline, segments=segments)
    ]
    failed_segments = sum(1 for segment in segment_items if segment["status"] == "failed")
    ready_segments = sum(1 for segment in segment_items if segment["status"] == "ready")
    running_segments = sum(1 for segment in segment_items if segment["status"] in {"queued", "running", "pending"})
    status = _overall_status(report=report, failed_segments=failed_segments, running_segments=running_segments)
    return {
        "contract_version": PROGRESS_CONTRACT_VERSION,
        "report_id": str(report.id),
        "chart_id": str(report.chart_id),
        "status": status,
        "total_segments": len(segment_items),
        "ready_segments": ready_segments,
        "failed_segments": failed_segments,
        "running_segments": running_segments,
        "segments": segment_items,
    }


def build_report_read_payload_v2(
    *,
    report: models.NatalReport,
    outline: models.ReportOutline | None,
    infographic: models.NatalInfographicData | None,
    facts: list[dict[str, Any]],
    segments: list[models.ReportSegmentGeneration],
    profile: PersonProfile | None = None,
) -> dict[str, Any]:
    """Build full v2 report API payload for web/mobile clients."""

    return {
        "contract_version": REPORT_API_CONTRACT_VERSION,
        "report": _report_payload(report),
        "progress": build_report_progress_v2(report=report, outline=outline, segments=segments),
        "outline": _reader_copy(outline.outline) if outline is not None else None,
        "infographic": _infographic_payload(infographic),
        "profile": _profile_payload(profile),
        "facts": _reader_copy(facts),
        "segments": [
            _segment_payload(segment, parent_status=report.status)
            for segment in _ordered_segments(outline=outline, segments=segments)
        ],
    }


def build_generation_status_payload(
    *,
    generation: models.NatalReportGeneration,
    report: models.NatalReport | None = None,
    outline: models.ReportOutline | None = None,
    segments: list[models.ReportSegmentGeneration] | None = None,
) -> dict[str, Any]:
    """Return persisted status and section diagnostics for an accepted generation id."""

    segment_items = _generation_section_diagnostics(
        outline=outline,
        segments=segments or [],
        parent_status=report.status if report is not None else generation.status,
    )
    payload = {
        "contract_version": "astrotype_v2_generation_status_v1",
        "generation_id": str(generation.generation_id),
        "status": generation.status,
        "profile_id": str(generation.profile_id),
        "report_id": str(report.id if report is not None else generation.report_id)
        if (report is not None or generation.report_id)
        else None,
        "celery_task_id": generation.celery_task_id,
        "sections": segment_items,
        "diagnostics": _public_generation_diagnostics(generation.diagnostics),
    }
    if report is not None:
        payload["links"] = {
            "report": f"/api/v1/astrotype-v2/reports/{report.id}",
            "progress": f"/api/v1/astrotype-v2/reports/{report.id}/progress",
        }
    return payload


def _overall_status(*, report: models.NatalReport, failed_segments: int, running_segments: int) -> str:
    if report.status == "narrative_failed":
        return report.status
    if failed_segments:
        return "failed"
    if report.status in {"complete", "ready"}:
        return "ready"
    if running_segments:
        return "running"
    return report.status


def _generation_section_diagnostics(
    *,
    outline: models.ReportOutline | None,
    segments: list[models.ReportSegmentGeneration],
    parent_status: str,
) -> list[dict[str, Any]]:
    segment_by_key = {segment.section_key: segment for segment in segments}
    outline_sections = outline.outline.get("sections", []) if outline is not None else []
    section_keys = list(outline.section_keys) if outline is not None and outline.section_keys else []
    if not section_keys:
        section_keys = [str(section.get("id")) for section in outline_sections if section.get("id")]
    if not section_keys:
        section_keys = sorted(segment_by_key)

    outline_by_key = {str(section.get("id")): section for section in outline_sections if section.get("id")}
    diagnostics: list[dict[str, Any]] = []
    for section_key in section_keys:
        outline_section = outline_by_key.get(section_key, {})
        segment = segment_by_key.get(section_key)
        diagnostics.append(
            {
                "section_id": section_key,
                "grounding_status": outline_section.get("grounding_status"),
                "owned_evidence_count": outline_section.get("owned_evidence_count"),
                "reference_evidence_count": outline_section.get("reference_evidence_count"),
                "segment_status": _project_segment_status(
                    segment.status if segment is not None else "pending", parent_status=parent_status
                ),
                "provider": segment.provider if segment is not None else None,
                "model": segment.model if segment is not None else None,
                "error": public_error_code(segment.status, segment.error) if segment is not None else None,
            }
        )
    return diagnostics


def _ordered_segments(
    *,
    outline: models.ReportOutline | None,
    segments: list[models.ReportSegmentGeneration],
) -> list[models.ReportSegmentGeneration]:
    by_key = {segment.section_key: segment for segment in segments}
    if outline is None or not outline.section_keys:
        return sorted(segments, key=lambda segment: segment.section_key)
    ordered = [by_key[key] for key in outline.section_keys if key in by_key]
    extras = sorted(
        (segment for segment in segments if segment.section_key not in outline.section_keys),
        key=lambda item: item.section_key,
    )
    return ordered + extras


def _project_segment_status(status: str, *, parent_status: str) -> str:
    # Shared outline rows describe the latest section attempt, not this report version.
    if parent_status == "narrative_failed" and status in {"queued", "running", "pending"}:
        return "failed"
    return status


def _segment_progress(segment: models.ReportSegmentGeneration, *, parent_status: str) -> dict[str, Any]:
    return {
        "section_key": segment.section_key,
        "status": _project_segment_status(segment.status, parent_status=parent_status),
        "provider": segment.provider,
        "model": segment.model,
        "prompt_version": segment.prompt_version,
        "error": public_error_code(segment.status, segment.error),
    }


def _segment_payload(segment: models.ReportSegmentGeneration, *, parent_status: str) -> dict[str, Any]:
    return {
        **_segment_progress(segment, parent_status=parent_status),
        "payload": public_segment_payload(segment),
    }


def public_segment_payload(segment: models.ReportSegmentGeneration) -> dict[str, Any]:
    # Never return a failed draft, provider request or arbitrary nested metadata.
    if segment.status != "ready" or not isinstance(segment.payload, dict):
        return {}
    response = segment.payload.get("response")
    if not isinstance(response, dict):
        return {}
    return {
        "response": {
            key: public_legacy_prose(response[key])
            for key in ("section_id", "title", "body")
            if isinstance(response.get(key), str)
        }
    }


def _public_generation_diagnostics(data: object) -> dict[str, Any]:
    if not isinstance(data, dict):
        return {}
    allowed = {
        "stage": (
            "started",
            "pipeline",
            "segments",
            "assembled",
            "publication_pending",
            "existing_report_reused",
            "existing_report_reused_after_wait",
        ),
        "error_code": (
            "self_queue_unavailable",
            "self_worker_interrupted",
            "self_refinement_interrupted",
            "narrative_worker_interrupted",
            "narrative_generation_failed",
        ),
        "source": ("birth_data_refinement",),
    }
    result = {key: data[key] for key, values in allowed.items() if data.get(key) in values}
    if isinstance(data.get("force"), bool):
        result["force"] = data["force"]
    return result


def public_reader_copy[T](value: T) -> T:
    return cast(T, _reader_copy(value))


def _reader_copy(value: Any, field: str = "") -> Any:
    # Published V2 snapshots may embed copies of diagnostics in several layers.
    if isinstance(value, dict):
        private = {
            "error",
            "errors",
            "error_code",
            "error_message",
            "diagnostics",
            "segment_diagnostics",
            "preview",
            "exception",
            "traceback",
            "private",
            "hypotheses",
            "hypothesis",
            "references_map",
            "prompt",
            "raw_response",
            "raw_error",
            "request",
            "response",
            "draft",
            "lease_token",
            "usage",
            "synthesis",
            "provider_request",
            "provider_response",
        }
        return {key: _reader_copy(item, key) for key, item in value.items() if key not in private}
    if isinstance(value, list):
        return [_reader_copy(item, field) for item in value]
    # Keep structural chart IDs and fact/evidence links usable by the V2 reader.
    if isinstance(value, str) and field not in {"id", "key"} and not field.endswith(("_id", "_ids", "_key", "_keys")):
        return public_legacy_prose(value)
    return value


def _report_payload(report: models.NatalReport) -> dict[str, Any]:
    return {
        "id": str(report.id),
        "chart_id": str(report.chart_id),
        "status": report.status,
        "version": report.version,
        "deterministic_payload": _reader_copy(report.deterministic_payload),
        "narrative_payload": _reader_copy(report.narrative_payload),
        "assembled_payload": _reader_copy(report.assembled_payload),
    }


def _infographic_payload(infographic: models.NatalInfographicData | None) -> dict[str, Any] | None:
    if infographic is None:
        return None
    return {
        "id": str(infographic.id),
        "status": infographic.status,
        "source_version": infographic.source_version,
        "calculation_layer": _reader_copy(infographic.calculation_layer),
    }


def _profile_payload(profile: PersonProfile | None) -> dict[str, Any] | None:
    if profile is None:
        return None
    return {
        "id": str(profile.id),
        "name": profile.name,
        "birth_date": profile.birth_date.isoformat(),
        "birth_time": profile.birth_time.isoformat() if profile.birth_time is not None else None,
        "birth_time_accuracy": profile.birth_time_accuracy,
        "birth_place": profile.birth_place,
        "timezone": profile.timezone,
        "latitude": profile.latitude,
        "longitude": profile.longitude,
    }
