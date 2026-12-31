"""Assemble final Astrotype v2 natal reports from validated segment artifacts."""

# ruff: noqa: RUF001

from __future__ import annotations

import hashlib
import json
import uuid
from collections import Counter
from collections.abc import Sequence
from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.astrotype_v2 import models
from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.llm_segments import AcceptedSelf
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.schemas import NatalReportSectionV2, NatalReportV2, ReportSegmentOutputV2
from app.modules.astrotype_v2.segment_errors import public_error_code
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from app.modules.astrotype_v2.segment_validation import SelfRefusalError, check_self_prose

REPORT_CONTRACT_VERSION = "natal_report_v2"

_SECTION_DISPLAY_METADATA: dict[str, dict[str, Any]] = {
    "core_pattern": {
        "label": "ядро личности",
        "subtitle": "главная формула",
        "aside_title": "Как это может ощущаться",
        "aside_bullets": [
            "сначала считать ситуацию, потом действовать",
            "искать точные слова для внутреннего ощущения",
            "соединять личный смысл с реальным шагом",
        ],
    },
    "perception_and_mind": {
        "label": "мышление и восприятие",
        "subtitle": "как собирается смысл",
        "aside_title": "Ментальный ритм",
        "aside_bullets": ["темп анализа", "фильтр деталей", "способ проверки"],
    },
    "emotional_regulation": {
        "label": "эмоциональная регуляция",
        "subtitle": "как перерабатывается переживание",
        "aside_title": "Эмоциональная опора",
        "aside_bullets": ["потребность в безопасности", "реакция на напряжение", "восстановление"],
    },
    "agency_and_desire": {
        "label": "воля и действие",
        "subtitle": "как включается инициатива",
        "aside_title": "Режим действия",
        "aside_bullets": ["импульс", "выдержка", "способ добиваться"],
    },
    "relationships_and_intimacy": {
        "label": "близость и отношения",
        "subtitle": "как строится контакт",
        "aside_title": "В отношениях",
        "aside_bullets": ["доверие", "границы", "язык привязанности"],
    },
    "growth_vector": {
        "label": "вектор роста",
        "subtitle": "куда направлена интеграция",
        "aside_title": "Точка развития",
        "aside_bullets": ["главное напряжение", "ресурс интеграции", "следующий шаг"],
    },
}


class ReportAssemblyError(ValueError):
    """Raised when validated segment artifacts cannot form a complete report."""


def assemble_natal_report_v2(
    *,
    chart_id: uuid.UUID,
    synthesis_row: models.NatalSynthesis,
    outline_row: models.ReportOutline,
    infographic_row: models.NatalInfographicData,
    segment_rows: list[models.ReportSegmentGeneration],
    version: int,
) -> NatalReportV2:
    """Assemble a final report contract without rewriting segment prose."""

    required_section_keys = _required_section_keys(outline_row)
    segments_by_key = _validate_segment_set(segment_rows=segment_rows, required_section_keys=required_section_keys)
    sections = [_section_from_segment(segments_by_key[section_key]) for section_key in required_section_keys]
    _validate_sections(sections=sections, synthesis_row=synthesis_row)
    evidence_index = _build_evidence_index(sections=sections)
    technical_basis = _build_technical_basis(
        synthesis_row=synthesis_row,
        outline_row=outline_row,
        infographic_row=infographic_row,
    )
    deterministic_payload = {
        "synthesis": synthesis_row.payload,
        "outline": outline_row.outline,
        "technical_basis": technical_basis,
    }
    narrative_payload = {
        "sections": [_section_payload(section, index) for index, section in enumerate(sections, start=1)],
        "section_order": required_section_keys,
        "evidence_index": evidence_index,
    }
    assembled_payload = {
        "contract_version": REPORT_CONTRACT_VERSION,
        "chart_id": str(chart_id),
        "version": version,
        "status": "complete",
        "reader_view": _reader_view_payload(),
        "input_hashes": _input_hashes(
            synthesis_row=synthesis_row,
            outline_row=outline_row,
            infographic_row=infographic_row,
            segment_rows=[segments_by_key[key] for key in required_section_keys],
        ),
        "version_lineage": {"previous_version": max(version - 1, 0), "version": version},
    }
    return NatalReportV2(
        chart_id=chart_id,
        version=version,
        status="complete",
        narrative_sections=sections,
        evidence_index=evidence_index,
        technical_basis=technical_basis,
        deterministic_payload=deterministic_payload,
        narrative_payload=narrative_payload,
        assembled_payload=assembled_payload,
    )


def build_deterministic_natal_report_row(
    *,
    chart_id: uuid.UUID,
    synthesis_row: models.NatalSynthesis,
    outline_row: models.ReportOutline,
    infographic_row: models.NatalInfographicData,
    previous_version: int | None = None,
) -> models.NatalReport:
    """Build a fetchable deterministic report row before any narrative segment exists."""

    next_version = (previous_version or 0) + 1
    technical_basis = _build_technical_basis(
        synthesis_row=synthesis_row,
        outline_row=outline_row,
        infographic_row=infographic_row,
    )
    deterministic_payload = {
        "synthesis": synthesis_row.payload,
        "outline": outline_row.outline,
        "technical_basis": technical_basis,
    }
    narrative_payload = {
        "sections": [],
        "section_order": _required_section_keys(outline_row),
    }
    assembled_payload = {
        "contract_version": REPORT_CONTRACT_VERSION,
        "chart_id": str(chart_id),
        "version": next_version,
        "status": "deterministic_ready",
        "reader_view": _reader_view_payload(status_label="Расчёт готов, текстовые разделы собираются"),
        "input_hashes": _input_hashes(
            synthesis_row=synthesis_row,
            outline_row=outline_row,
            infographic_row=infographic_row,
            segment_rows=[],
        ),
        "version_lineage": {"previous_version": previous_version, "version": next_version},
    }
    return models.NatalReport(
        chart_id=chart_id,
        synthesis_id=getattr(synthesis_row, "id", None),
        outline_id=getattr(outline_row, "id", None),
        infographic_data_id=getattr(infographic_row, "id", None),
        status="deterministic_ready",
        version=next_version,
        deterministic_payload=deterministic_payload,
        narrative_payload=narrative_payload,
        assembled_payload=assembled_payload,
    )


def build_natal_report_row(
    *,
    chart_id: uuid.UUID,
    synthesis_row: models.NatalSynthesis,
    outline_row: models.ReportOutline,
    infographic_row: models.NatalInfographicData,
    segment_rows: list[models.ReportSegmentGeneration],
    previous_version: int | None = None,
) -> models.NatalReport:
    """Build the next versioned report row without mutating older rows."""

    next_version = (previous_version or 0) + 1
    report = assemble_natal_report_v2(
        chart_id=chart_id,
        synthesis_row=synthesis_row,
        outline_row=outline_row,
        infographic_row=infographic_row,
        segment_rows=segment_rows,
        version=next_version,
    )
    assembled_payload = report.assembled_payload | {
        "version_lineage": {"previous_version": previous_version, "version": next_version}
    }
    return models.NatalReport(
        chart_id=chart_id,
        synthesis_id=getattr(synthesis_row, "id", None),
        outline_id=getattr(outline_row, "id", None),
        infographic_data_id=getattr(infographic_row, "id", None),
        status=report.status,
        version=next_version,
        deterministic_payload=report.deterministic_payload,
        narrative_payload=report.narrative_payload,
        assembled_payload=assembled_payload,
    )


def build_partial_natal_report_row(
    *,
    chart_id: uuid.UUID,
    synthesis_row: models.NatalSynthesis,
    outline_row: models.ReportOutline,
    infographic_row: models.NatalInfographicData,
    segment_rows: list[models.ReportSegmentGeneration],
    previous_version: int | None = None,
) -> models.NatalReport:
    """Build a report artifact from ready sections plus stored section diagnostics."""

    next_version = (previous_version or 0) + 1
    required_section_keys = _required_section_keys(outline_row)
    by_key = {segment.section_key: segment for segment in segment_rows}
    ready_segments = [by_key[key] for key in required_section_keys if key in by_key and by_key[key].status == "ready"]
    if not ready_segments:
        raise ReportAssemblyError("partial report requires at least one ready segment")

    sections = [_section_from_segment(segment) for segment in ready_segments]
    _validate_sections(sections=sections, synthesis_row=synthesis_row)
    evidence_index = _build_evidence_index(sections=sections)
    technical_basis = _build_technical_basis(
        synthesis_row=synthesis_row,
        outline_row=outline_row,
        infographic_row=infographic_row,
    )
    diagnostics = _segment_diagnostics(segment_rows=segment_rows)
    deterministic_payload = {
        "synthesis": synthesis_row.payload,
        "outline": outline_row.outline,
        "technical_basis": technical_basis,
    }
    narrative_payload = {
        "sections": [_section_payload(section, index) for index, section in enumerate(sections, start=1)],
        "section_order": required_section_keys,
        "evidence_index": evidence_index,
        "segment_diagnostics": diagnostics,
    }
    assembled_payload = {
        "contract_version": REPORT_CONTRACT_VERSION,
        "chart_id": str(chart_id),
        "version": next_version,
        "status": "partial",
        "reader_view": _reader_view_payload(status_label="Часть текстовых разделов готова"),
        "input_hashes": _input_hashes(
            synthesis_row=synthesis_row,
            outline_row=outline_row,
            infographic_row=infographic_row,
            segment_rows=ready_segments,
        ),
        "version_lineage": {"previous_version": previous_version, "version": next_version},
    }
    return models.NatalReport(
        chart_id=chart_id,
        synthesis_id=getattr(synthesis_row, "id", None),
        outline_id=getattr(outline_row, "id", None),
        infographic_data_id=getattr(infographic_row, "id", None),
        status="partial",
        version=next_version,
        deterministic_payload=deterministic_payload,
        narrative_payload=narrative_payload,
        assembled_payload=assembled_payload,
    )


def _required_section_keys(outline_row: models.ReportOutline) -> list[str]:
    if outline_row.section_keys:
        return list(outline_row.section_keys)
    sections = outline_row.outline.get("sections", [])
    keys = [section["id"] for section in sections if "id" in section]
    if not keys:
        raise ReportAssemblyError("missing required sections in outline")
    return keys


def _validate_segment_set(
    *,
    segment_rows: list[models.ReportSegmentGeneration],
    required_section_keys: list[str],
) -> dict[str, models.ReportSegmentGeneration]:
    counts = Counter(segment.section_key for segment in segment_rows)
    duplicates = sorted(section_key for section_key, count in counts.items() if count > 1)
    if duplicates:
        raise ReportAssemblyError(f"duplicate section artifacts: {duplicates}")

    by_key = {segment.section_key: segment for segment in segment_rows}
    missing = sorted(set(required_section_keys) - set(by_key))
    if missing:
        raise ReportAssemblyError(f"missing required sections: {missing}")

    not_ready = sorted(key for key in required_section_keys if by_key[key].status != "ready")
    if not_ready:
        raise ReportAssemblyError(f"segments not ready: {not_ready}")
    return by_key


def _section_from_segment(segment_row: models.ReportSegmentGeneration) -> NatalReportSectionV2:
    response = ReportSegmentOutputV2.model_validate(segment_row.payload.get("response", {}))
    if response.section_id != segment_row.section_key:
        raise ReportAssemblyError("segment response section mismatch")
    return NatalReportSectionV2(
        section_id=response.section_id,
        title=response.title,
        body=response.body,
        covered_theme_ids=list(response.covered_theme_ids),
        evidence_ids=list(response.evidence_ids),
        source_segment_hash=segment_row.payload.get("response_hash"),
    )


def _segment_diagnostics(segment_rows: list[models.ReportSegmentGeneration]) -> list[dict[str, Any]]:
    return [
        {
            "section_key": segment.section_key,
            "status": segment.status,
            "error": public_error_code(segment.status, segment.error),
        }
        for segment in segment_rows
        if segment.status != "ready"
    ]


def _section_payload(section: NatalReportSectionV2, index: int) -> dict[str, Any]:
    payload = section.model_dump(mode="json")
    payload["reader_display"] = _section_reader_display(section=section, index=index)
    return payload


def _section_reader_display(*, section: NatalReportSectionV2, index: int) -> dict[str, Any]:
    metadata = _SECTION_DISPLAY_METADATA.get(section.section_id, {})
    label = metadata.get("label") or section.title.lower()
    return {
        "eyebrow": f"{index:02d} · {label}",
        "subtitle": metadata.get("subtitle") or "главная линия раздела",
        "aside_title": metadata.get("aside_title") or "В фокусе",
        "aside_bullets": metadata.get("aside_bullets") or _fallback_aside_bullets(section.body),
    }


def _reader_view_payload(*, status_label: str = "Полный отчёт готов") -> dict[str, Any]:
    return {
        "contract_version": "astrotype_v2_reader_view_v1",
        "layout_order": ["hero", "narrative", "calculation_layer"],
        "hero": {
            "eyebrow": "Astrotype v2 · натальный отчёт",
            "title": "Натальный портрет личности",
            "status_label": status_label,
            "calculation_label": "Карта и расчёт ниже",
            "pdf_label": "Скачать PDF",
        },
    }


def _fallback_aside_bullets(body: str) -> list[str]:
    sentences = [sentence.strip(" .") for sentence in body.replace("\n", " ").split(".") if sentence.strip()]
    return sentences[:3] or ["ключевой мотив раздела"]


def _validate_sections(*, sections: list[NatalReportSectionV2], synthesis_row: models.NatalSynthesis) -> None:
    bodies = [_canonical_text(section.body) for section in sections]
    duplicate_bodies = [body for body, count in Counter(bodies).items() if count > 1]
    if duplicate_bodies:
        raise ReportAssemblyError("duplicate narrative section body")

    known_evidence_ids = _known_evidence_ids(synthesis_row)
    used_evidence_ids = {evidence_id for section in sections for evidence_id in section.evidence_ids}
    missing_evidence_ids = sorted(used_evidence_ids - known_evidence_ids)
    if missing_evidence_ids:
        raise ReportAssemblyError(f"missing evidence in deterministic basis: {missing_evidence_ids}")

    for section in sections:
        if not section.covered_theme_ids:
            raise ReportAssemblyError(f"section {section.section_id} has no covered themes")
        if not section.evidence_ids:
            raise ReportAssemblyError(f"section {section.section_id} has no evidence ids")


def _known_evidence_ids(synthesis_row: models.NatalSynthesis) -> set[str]:
    ids: set[str] = set()
    for theme in synthesis_row.payload.get("dominant_themes", []):
        ids.update(str(evidence_id) for evidence_id in theme.get("evidence_ids", []))
    return ids


def _build_evidence_index(*, sections: list[NatalReportSectionV2]) -> dict[str, dict[str, Any]]:
    index: dict[str, dict[str, Any]] = {}
    for section in sections:
        for evidence_id in section.evidence_ids:
            entry = index.setdefault(evidence_id, {"evidence_id": evidence_id, "section_ids": [], "theme_ids": []})
            if section.section_id not in entry["section_ids"]:
                entry["section_ids"].append(section.section_id)
            for theme_id in section.covered_theme_ids:
                if theme_id not in entry["theme_ids"]:
                    entry["theme_ids"].append(theme_id)
    return dict(sorted(index.items()))


def _build_technical_basis(
    *,
    synthesis_row: models.NatalSynthesis,
    outline_row: models.ReportOutline,
    infographic_row: models.NatalInfographicData,
) -> dict[str, Any]:
    return {
        "contract_version": "natal_report_technical_basis_v2",
        "source_version": outline_row.source_version,
        "facts_version": synthesis_row.facts_version,
        "calculation_layer": infographic_row.calculation_layer,
        "synthesis_summary": {
            "input_fact_keys": synthesis_row.payload.get("input_fact_keys", []),
            "dominant_theme_ids": [theme.get("id") for theme in synthesis_row.payload.get("dominant_themes", [])],
        },
        "outline_summary": {
            "section_keys": list(outline_row.section_keys),
            "section_count": len(outline_row.section_keys),
        },
    }


def _input_hashes(
    *,
    synthesis_row: models.NatalSynthesis,
    outline_row: models.ReportOutline,
    infographic_row: models.NatalInfographicData,
    segment_rows: list[models.ReportSegmentGeneration],
) -> dict[str, Any]:
    return {
        "synthesis": _stable_hash(synthesis_row.payload),
        "outline": _stable_hash(outline_row.outline),
        "infographic": _stable_hash(infographic_row.calculation_layer),
        "segments": {
            segment.section_key: segment.payload.get("response_hash") or _stable_hash(segment.payload)
            for segment in segment_rows
        },
    }


def _canonical_text(text: str) -> str:
    return " ".join(text.lower().split())


def _stable_hash(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()


def validate_self_chapters(
    edition: models.SelfEditionV3,
    job: models.SelfJobV3,
    accepted: AcceptedSelf,
    chapters: Sequence[models.SelfChapterV3],
) -> None:
    """Check S08 rows before indexing; never echo an untrusted key or body."""
    plan = accepted.plan
    scope = (edition.id, edition.profile_id, edition.user_id)
    if (
        not plan.complete
        or edition.narrative_version != "self_v3"
        or edition.plan_version != plan.version
        or edition.plan != list(plan.keys)
        or edition.snapshot_id != accepted.packet.snapshot_id
        or (job.edition_id, job.profile_id, job.user_id) != scope
        or not isinstance(job.policy, dict)
        or not all(isinstance(job.policy.get(k), str) and job.policy[k].strip() for k in ("prompt", "model"))
    ):
        raise ValueError("self_plan_mismatch")
    expected = Counter(five.tasks(job.policy["prompt"], plan.keys))
    actual = Counter(
        row.chapter_key if isinstance(row.chapter_key, str) and row.chapter_key in expected else "unknown"
        for row in chapters
    )
    if actual != expected:
        missing = ",".join((expected - actual).elements())
        extra = ",".join(sorted((actual - expected).elements()))
        raise ValueError(f"self_chapter_set: missing={missing} extra={extra}")
    provenance = {
        "snapshot": str(edition.snapshot_id),
        "plan": plan.version,
        "prompt": job.policy["prompt"],
        "model": job.policy["model"],
    }
    for row in chapters:
        # The composite FK binds attempt_id to this exact successful chapter.
        if (
            (row.edition_id, row.profile_id, row.user_id) != scope
            or row.stage != "chapter"
            or row.attempt_status != "succeeded"
            or row.provenance != provenance
        ):
            raise ValueError("self_chapter_lineage")
        if not isinstance(row.body, str) or not row.body.strip():
            raise ValueError("self_chapter_empty")


def check_manuscript(accepted: AcceptedSelf, bodies: dict[str, str]) -> None:
    check_self_bodies(accepted.packet, accepted.plan.keys, bodies)


def check_self_bodies(packet: SelfPacket, keys: Sequence[str], bodies: dict[str, str]) -> None:
    if bodies.keys() != set(keys):
        raise ValueError("self_chapter_set")
    if len(set(bodies.values())) != len(bodies):
        raise ValueError("self_duplicate_body")
    previous: set[tuple[str, str]] = set()
    for body in bodies.values():
        if not body.strip():
            raise ValueError("self_chapter_empty")
        signs: set[tuple[str, str]] = set()
        try:
            check_self_prose(body, packet.rows, asserted_signs=signs)
        except SelfRefusalError as error:
            raise ValueError("self_fact_conflict" if error.stage == "fact" else "self_chapter_invalid") from None
        # A single unsupported placement stays nonblocking. Only compare explicit
        # assertions from different chapters, never psychological interpretations.
        if any(planet == other and sign != prior for planet, sign in signs for other, prior in previous):
            raise ValueError("self_fact_conflict")
        previous.update(signs)


def assemble_self_v3(
    edition: models.SelfEditionV3,
    job: models.SelfJobV3,
    accepted: AcceptedSelf,
    chapters: Sequence[models.SelfChapterV3],
) -> dict[str, list[dict[str, str]]]:
    """Return only the public narrative payload, in frozen outline order."""
    validate_self_chapters(edition, job, accepted, chapters)
    bodies = five.expand(job.policy["prompt"], {row.chapter_key: row.body for row in chapters})
    check_manuscript(accepted, bodies)
    return {
        "sections": [
            {"key": c.topic.key, "title": c.topic.title, "body": bodies[c.topic.key]} for c in accepted.plan.chapters
        ]
    }


async def load_self_payload_v3(
    db: AsyncSession, *, user_id: uuid.UUID, profile_id: uuid.UUID, edition_id: uuid.UUID
) -> dict[str, list[dict[str, str]]]:
    """Read inside the authorized publisher's transaction. No switch or commit here."""
    _, payload = await load_self_original(db, user_id=user_id, profile_id=profile_id, edition_id=edition_id)
    return payload


async def load_self_original(
    db: AsyncSession, *, user_id: uuid.UUID, profile_id: uuid.UUID, edition_id: uuid.UUID
) -> tuple[AcceptedSelf, dict[str, list[dict[str, str]]]]:
    """Keep the verified source and its private synthesis together inside the backend."""
    scope = dict(user_id=user_id, profile_id=profile_id, edition_id=edition_id)
    try:
        accepted = await AstrotypeV2Repository(db).load_self_synthesis(**scope)
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        # Do not expose Pydantic diagnostics containing private synthesis inputs.
        raise ValueError("self_plan_mismatch") from None
    if accepted is None:
        raise ValueError("self_assembly_unavailable")
    edition = await db.scalar(
        select(models.SelfEditionV3)
        .filter_by(id=edition_id, user_id=user_id, profile_id=profile_id)
        .execution_options(populate_existing=True)
    )
    job = await db.scalar(select(models.SelfJobV3).filter_by(**scope).execution_options(populate_existing=True))
    if edition is None or job is None:
        raise ValueError("self_assembly_unavailable")
    rows = await db.scalars(select(models.SelfChapterV3).filter_by(**scope).execution_options(populate_existing=True))
    return accepted, assemble_self_v3(edition, job, accepted, rows.all())
