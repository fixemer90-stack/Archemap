"""Shared natal chart evidence and inert handlers for queued Self V2 deliveries."""

from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, date, datetime, time, timedelta
from typing import Any

from app.chart_engine import ephemeris
from app.chart_engine.chart import build_chart
from app.config import settings
from app.modules.analytics.schemas import BusinessEventInput, EventType, Product
from app.modules.analytics.service import emit_business_event
from app.modules.astrotype_v2 import models
from app.modules.astrotype_v2.chart_adapter import NatalTimingProvenance, build_natal_chart_rows, resolve_birth_utc
from app.modules.astrotype_v2.chart_persistence import persist_natal_chart_rows
from app.modules.astrotype_v2.fact_extractor import (
    build_aspect_fact_rows,
    build_balance_pattern_fact_rows,
    build_placement_fact_rows,
)
from app.modules.astrotype_v2.interval_adaptive import LIMIT
from app.modules.astrotype_v2.interval_admission import Admission, admit
from app.modules.astrotype_v2.interval_snapshot import ProofContext
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.time_domain import birth_domain
from app.modules.profiles.models import PersonProfile, ProfileBirthDataRevision
from workers.celery_app import app
from workers.tasks.self_jobs import run_self_job as run_self_job

_ENGINE_VERSION = "0.1.6"


@dataclass(frozen=True, slots=True)
class _RevisionChartInput:
    id: uuid.UUID
    birth_date: date
    birth_time: time | None
    birth_time_accuracy: str
    birth_place: str
    latitude: float
    longitude: float
    timezone: str


@app.task(name="astrotype_v2.generate_natal_report", ignore_result=True)  # type: ignore[untyped-decorator]
def generate_natal_report_v2(
    *,
    profile_id: str,
    user_id: str,
    generation_id: str,
    revision_id: str | None = None,
    force: bool = False,
) -> dict[str, str]:
    """Acknowledge stale orders and refinements without reading or changing history."""
    return {"status": "retired"}


@app.task(name="astrotype_v2.reconcile_interrupted_narratives", ignore_result=True)  # type: ignore[untyped-decorator]
def reconcile_interrupted_narratives() -> int:
    """Consume stale beat messages without recovering or finalizing any reports."""
    return 0


def _chart_input_from_revision(*, profile: PersonProfile, revision: ProfileBirthDataRevision) -> _RevisionChartInput:
    """Rebuild from the committed immutable snapshot, not later profile mutations."""

    snapshot = revision.new_snapshot
    birth_time_value = snapshot["birth_time"]
    snapshot_birth_time = time.fromisoformat(birth_time_value) if isinstance(birth_time_value, str) else None
    return _RevisionChartInput(
        id=profile.id,
        birth_date=profile.birth_date,
        birth_time=snapshot_birth_time,
        birth_time_accuracy=str(snapshot["birth_time_accuracy"]),
        birth_place=str(snapshot["birth_place"]),
        latitude=float(snapshot["latitude"]),
        longitude=float(snapshot["longitude"]),
        timezone=str(snapshot["timezone"]),
    )


def prepare_self_v3_evidence(
    profile: PersonProfile | _RevisionChartInput,
    *,
    accepts_core: Callable[[dict[str, object]], bool],
    zone_version: str,
    tolerance: timedelta | None = None,
    bounds: tuple[datetime, datetime] | None = None,
    budget: int = LIMIT,
) -> Admission:
    """CPU-bound S02 preflight, before planning or provider dispatch. S03 supplies core policy."""
    domain = birth_domain(
        profile.birth_date,
        profile.timezone,
        profile.birth_time_accuracy,
        profile.birth_time,
        tolerance=tolerance,
        bounds=bounds,
    )
    engine_version = ephemeris.strict_engine_version()
    source = _stable_hash(
        {
            "profile": str(profile.id),
            "lat": profile.latitude,
            "lon": profile.longitude,
            "date": profile.birth_date.isoformat(),
            "clock": str(profile.birth_time),
            "bounds": str(bounds),
            "tolerance": str(tolerance),
        }
    )
    context = ProofContext(domain, zone_version, f"{_ENGINE_VERSION}:swiss:{engine_version}", "self-claims-v1", source)
    return admit(context, profile.latitude, profile.longitude, accepts_core, budget)


async def prepare_self_v3_chart(
    *, repository: AstrotypeV2Repository, profile: PersonProfile | _RevisionChartInput, user_id: uuid.UUID
) -> models.NatalChart:
    """Exact-only chart persistence. Use prepare_self_v3_evidence for admission."""
    timing = NatalTimingProvenance(profile.birth_time_accuracy, profile.birth_time)
    expected = resolve_birth_utc(profile.birth_date, timing.require_self_v3_time(), profile.timezone)
    chart = await _get_or_create_chart(repository=repository, profile=profile, user_id=user_id)
    if (chart.calculation_payload or {}).get(
        "birth_time_proof"
    ) != timing.as_payload() or chart.birth_datetime_utc != expected:
        raise ValueError("birth_time_clarification_required")
    return chart


async def _get_or_create_chart(
    *,
    repository: AstrotypeV2Repository,
    profile: PersonProfile | _RevisionChartInput,
    user_id: uuid.UUID,
) -> models.NatalChart:
    if profile.latitude == 0.0 and profile.longitude == 0.0:
        raise ValueError("Координаты места рождения не определены. Укажите место рождения в профиле.")
    birth_time = profile.birth_time or time(12, 0)
    birth_dt_utc = resolve_birth_utc(profile.birth_date, birth_time, profile.timezone)
    input_payload = {
        "profile_id": str(profile.id),
        "birth_date": profile.birth_date.isoformat(),
        "birth_time": birth_time.isoformat(),
        "birth_time_accuracy": profile.birth_time_accuracy,
        "birth_place": profile.birth_place,
        "latitude": profile.latitude,
        "longitude": profile.longitude,
        "timezone": profile.timezone,
    }
    input_hash = _stable_hash(input_payload)
    existing_chart = await repository.get_chart_by_profile_engine_input(
        profile_id=profile.id,
        engine_version=_ENGINE_VERSION,
        input_hash=input_hash,
    )
    if existing_chart is not None:
        return existing_chart

    chart_data = build_chart(
        birth_datetime=birth_dt_utc,
        latitude=profile.latitude,
        longitude=profile.longitude,
        timezone_name=profile.timezone,
    )
    rows = build_natal_chart_rows(
        chart_data=chart_data,
        user_id=user_id,
        profile_id=profile.id,
        engine_version=_ENGINE_VERSION,
        input_hash=input_hash,
        timing_provenance=NatalTimingProvenance(
            birth_time_accuracy=profile.birth_time_accuracy,
            birth_time=profile.birth_time,
        ),
    )
    await persist_natal_chart_rows(repository, rows)
    if settings.BUSINESS_MONITORING_ENABLED and settings.BUSINESS_NATAL_CHART_CAPTURE_ENABLED:
        # A cache hit returns above: neither report regeneration nor later enablement
        # retroactively creates this fact. The caller commits the normalized chart,
        # its report/infographic foundation and this fact/outbox before narrative.
        await emit_business_event(
            repository.session,
            BusinessEventInput(
                event_type=EventType.NATAL_CHART_CREATED,
                entity_id=rows.chart.id,
                subject_id=rows.chart.user_id,
                product=Product.SELF,
                occurred_at=datetime.now(UTC),
            ),
        )
    return rows.chart


async def _create_fact_rows(
    *,
    repository: AstrotypeV2Repository,
    chart_id: uuid.UUID,
    positions: list[models.NatalPlanetPosition],
    aspects: list[models.NatalAspect],
    balances: list[models.NatalChartBalance],
    patterns: list[models.NatalChartPattern],
) -> tuple[list[models.NatalFact], list[models.NatalFactEvidence]]:
    placement_facts, placement_evidence = build_placement_fact_rows(chart_id=chart_id, positions=positions)
    balance_facts, balance_evidence = build_balance_pattern_fact_rows(
        chart_id=chart_id,
        placements=placement_facts,
        balances=balances,
        patterns=patterns,
    )
    aspect_facts, aspect_evidence = await build_aspect_fact_rows(
        repository,
        chart_id=chart_id,
        aspects=aspects,
    )
    facts = [*placement_facts, *balance_facts, *aspect_facts]
    evidence = [*placement_evidence, *balance_evidence, *aspect_evidence]
    await repository.add_many(facts)
    await repository.add_many(evidence)
    await repository.flush()
    return facts, evidence


def _stable_hash(payload: Any) -> str:
    encoded = json.dumps(payload, ensure_ascii=False, sort_keys=True, default=str).encode("utf-8")
    return hashlib.sha256(encoded).hexdigest()
