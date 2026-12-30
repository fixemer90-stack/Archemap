"""Async repository layer for the Astrotype v2 bounded context."""

from __future__ import annotations

import json
import uuid
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import timedelta
from typing import Any, TypeVar, cast

from sqlalchemy import func, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.models import BaseModel
from app.modules.astrotype_v2 import models
from app.modules.astrotype_v2 import self_expert as expert
from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.llm_segments import AcceptedSelf, accept_self
from app.modules.astrotype_v2.outline import SELF_V3, restore_self_outline
from app.modules.astrotype_v2.reference_data import canonicalize_body_pair
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.astrotype_v2.self_prompts_v3 import PORTRAIT_PROMPTS
from app.modules.profiles.models import PersonProfile, ProfileActiveNatalReport
from app.modules.users.models import User

_V2Model = TypeVar("_V2Model", bound=BaseModel)


@dataclass(frozen=True, slots=True)
class StoredSelfEdition:
    """Detached, private read model; no live profile, prompt or policy defaults."""

    edition_id: uuid.UUID
    snapshot_id: uuid.UUID
    version: int
    narrative_version: str
    plan_version: str
    plan: tuple[str, ...]
    source_revision: str
    engine_version: str
    rules_version: str
    chart: dict[str, Any]
    facts: dict[str, Any]
    limitations: tuple[str, ...]


class AstrotypeV2Repository:
    """Persistence boundary for v2 natal chart, fact, synthesis, and report artifacts."""

    def __init__(self, session: AsyncSession) -> None:
        self.session = session

    async def add(self, instance: _V2Model) -> _V2Model:
        """Add one v2 model instance to the current unit of work."""
        self.session.add(instance)
        return instance

    async def add_many(self, instances: Sequence[_V2Model]) -> Sequence[_V2Model]:
        """Add several v2 model instances to the current unit of work."""
        self.session.add_all(list(instances))
        return instances

    async def flush(self) -> None:
        """Flush the current unit of work without committing it."""
        await self.session.flush()

    async def list_aspect_definitions(self) -> list[models.AspectDefinition]:
        """Return canonical v2 aspect type definitions."""
        result = await self.session.execute(
            select(models.AspectDefinition).order_by(models.AspectDefinition.sort_order)
        )
        return list(result.scalars().all())

    async def get_aspect_definition(self, code: str) -> models.AspectDefinition | None:
        """Return one canonical v2 aspect type definition by code."""
        result = await self.session.execute(select(models.AspectDefinition).where(models.AspectDefinition.code == code))
        return result.scalar_one_or_none()

    async def get_aspect_pair_interpretation(
        self,
        *,
        aspect_code: str,
        planet_a: str,
        planet_b: str,
        locale: str = "ru",
        source_version: str = "v2.0",
    ) -> models.AspectPairInterpretation | None:
        """Return one enabled v2 pair interpretation by canonical pair/version key."""
        canonical_planet_a, canonical_planet_b = canonicalize_body_pair(planet_a, planet_b)
        result = await self.session.execute(
            select(models.AspectPairInterpretation).where(
                models.AspectPairInterpretation.aspect_code == aspect_code,
                models.AspectPairInterpretation.planet_a == canonical_planet_a,
                models.AspectPairInterpretation.planet_b == canonical_planet_b,
                models.AspectPairInterpretation.locale == locale,
                models.AspectPairInterpretation.source_version == source_version,
                models.AspectPairInterpretation.enabled.is_(True),
            )
        )
        return result.scalar_one_or_none()

    async def get_chart(self, chart_id: uuid.UUID) -> models.NatalChart | None:
        """Return one v2 natal chart by id."""
        result = await self.session.execute(select(models.NatalChart).where(models.NatalChart.id == chart_id))
        return result.scalar_one_or_none()

    async def get_chart_by_profile_engine_input(
        self,
        *,
        profile_id: uuid.UUID,
        engine_version: str,
        input_hash: str,
    ) -> models.NatalChart | None:
        """Return the v2 chart row for the profile/engine/input idempotency key."""
        result = await self.session.execute(
            select(models.NatalChart).where(
                models.NatalChart.profile_id == profile_id,
                models.NatalChart.engine_version == engine_version,
                models.NatalChart.input_hash == input_hash,
            )
        )
        return result.scalar_one_or_none()

    async def list_planet_positions_for_chart(self, chart_id: uuid.UUID) -> list[models.NatalPlanetPosition]:
        """Return v2 planet/body positions for one chart."""
        result = await self.session.execute(
            select(models.NatalPlanetPosition)
            .where(models.NatalPlanetPosition.chart_id == chart_id)
            .order_by(models.NatalPlanetPosition.body)
        )
        return list(result.scalars().all())

    async def list_houses_for_chart(self, chart_id: uuid.UUID) -> list[models.NatalHouse]:
        """Return v2 house cusps for one chart."""
        result = await self.session.execute(
            select(models.NatalHouse)
            .where(models.NatalHouse.chart_id == chart_id)
            .order_by(models.NatalHouse.house_number)
        )
        return list(result.scalars().all())

    async def list_aspects_for_chart(self, chart_id: uuid.UUID) -> list[models.NatalAspect]:
        """Return v2 aspects for one chart."""
        result = await self.session.execute(
            select(models.NatalAspect)
            .where(models.NatalAspect.chart_id == chart_id)
            .order_by(models.NatalAspect.body_a, models.NatalAspect.body_b, models.NatalAspect.aspect_code)
        )
        return list(result.scalars().all())

    async def list_balances_for_chart(self, chart_id: uuid.UUID) -> list[models.NatalChartBalance]:
        """Return v2 deterministic balance rows for one chart."""
        result = await self.session.execute(
            select(models.NatalChartBalance)
            .where(models.NatalChartBalance.chart_id == chart_id)
            .order_by(models.NatalChartBalance.category, models.NatalChartBalance.rank, models.NatalChartBalance.key)
        )
        return list(result.scalars().all())

    async def list_patterns_for_chart(self, chart_id: uuid.UUID) -> list[models.NatalChartPattern]:
        """Return v2 deterministic pattern rows for one chart."""
        result = await self.session.execute(
            select(models.NatalChartPattern)
            .where(models.NatalChartPattern.chart_id == chart_id)
            .order_by(models.NatalChartPattern.pattern_code)
        )
        return list(result.scalars().all())

    async def list_facts_for_chart(self, chart_id: uuid.UUID) -> list[models.NatalFact]:
        """Return deterministic facts for one v2 chart."""
        result = await self.session.execute(
            select(models.NatalFact)
            .where(models.NatalFact.chart_id == chart_id)
            .order_by(models.NatalFact.section_hint, models.NatalFact.fact_type, models.NatalFact.fact_key)
        )
        return list(result.scalars().all())

    async def list_fact_evidence(self, fact_id: uuid.UUID) -> list[models.NatalFactEvidence]:
        """Return deterministic source links for one v2 fact."""
        result = await self.session.execute(
            select(models.NatalFactEvidence)
            .where(models.NatalFactEvidence.fact_id == fact_id)
            .order_by(models.NatalFactEvidence.source_table, models.NatalFactEvidence.source_key)
        )
        return list(result.scalars().all())

    async def get_synthesis_for_chart(self, chart_id: uuid.UUID) -> models.NatalSynthesis | None:
        """Return the deterministic synthesis for one v2 chart."""
        result = await self.session.execute(
            select(models.NatalSynthesis)
            .where(models.NatalSynthesis.chart_id == chart_id)
            .order_by(models.NatalSynthesis.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_outline_for_chart(self, chart_id: uuid.UUID) -> models.ReportOutline | None:
        """Return the latest deterministic report outline for one v2 chart."""
        result = await self.session.execute(
            select(models.ReportOutline)
            .where(models.ReportOutline.chart_id == chart_id)
            .order_by(models.ReportOutline.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def list_segments_for_outline(self, outline_id: uuid.UUID) -> list[models.ReportSegmentGeneration]:
        """Return all section generation artifacts for one v2 report outline."""
        result = await self.session.execute(
            select(models.ReportSegmentGeneration)
            .where(models.ReportSegmentGeneration.outline_id == outline_id)
            .order_by(models.ReportSegmentGeneration.section_key)
        )
        return list(result.scalars().all())

    async def get_infographic_data_for_chart(self, chart_id: uuid.UUID) -> models.NatalInfographicData | None:
        """Return latest deterministic calculation-layer data for one v2 chart."""
        result = await self.session.execute(
            select(models.NatalInfographicData)
            .where(models.NatalInfographicData.chart_id == chart_id)
            .order_by(models.NatalInfographicData.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_report(self, report_id: uuid.UUID) -> models.NatalReport | None:
        """Return one v2 report artifact by id."""
        result = await self.session.execute(select(models.NatalReport).where(models.NatalReport.id == report_id))
        return result.scalar_one_or_none()

    async def get_owned_report_chart_id(self, *, report_id: uuid.UUID, user_id: uuid.UUID) -> uuid.UUID | None:
        """Resolve ownership using metadata only, before loading report payload JSON."""
        return cast(
            uuid.UUID | None,
            await self.session.scalar(
                select(models.NatalReport.chart_id)
                .join(models.NatalChart, models.NatalReport.chart_id == models.NatalChart.id)
                .join(PersonProfile, PersonProfile.id == models.NatalChart.profile_id)
                .where(
                    models.NatalReport.id == report_id,
                    models.NatalChart.user_id == user_id,
                    PersonProfile.user_id == user_id,
                )
                .with_for_update(read=True)
            ),
        )

    async def get_owned_self_edition_id(self, *, report_id: uuid.UUID, user_id: uuid.UUID) -> uuid.UUID | None:
        """Authorize candidate identity without selecting its plan, source or prose."""
        edition = models.SelfEditionV3
        return cast(
            uuid.UUID | None,
            await self.session.scalar(
                select(edition.id)
                .join(PersonProfile, PersonProfile.id == edition.profile_id)
                .where(edition.id == report_id, edition.user_id == user_id, PersonProfile.user_id == user_id)
                .with_for_update(read=True)
            ),
        )

    async def profile_is_owned(self, *, profile_id: uuid.UUID, user_id: uuid.UUID) -> bool:
        """Return whether the generation target belongs to the authenticated user."""
        owned_id = await self.session.scalar(
            select(PersonProfile.id)
            .where(PersonProfile.id == profile_id, PersonProfile.user_id == user_id)
            .with_for_update(read=True)
        )
        return owned_id is not None

    async def get_report_for_user(
        self, *, report_id: uuid.UUID, user_id: uuid.UUID, profile_id: uuid.UUID | None = None
    ) -> models.NatalReport | None:
        """Return an owned report, optionally scoped to the generation's profile."""
        query = (
            select(models.NatalReport)
            .join(models.NatalChart, models.NatalReport.chart_id == models.NatalChart.id)
            .where(
                models.NatalReport.id == report_id,
                models.NatalChart.user_id == user_id,
            )
        )
        if profile_id is not None:
            query = query.where(models.NatalChart.profile_id == profile_id)
        result = await self.session.execute(query)
        return result.scalar_one_or_none()

    async def get_report_for_generation(
        self, *, generation_id: uuid.UUID, user_id: uuid.UUID, profile_id: uuid.UUID
    ) -> models.NatalReport | None:
        """Return the report created by one generation id, only when owned by the user."""
        result = await self.session.execute(
            select(models.NatalReport)
            .join(models.NatalChart, models.NatalReport.chart_id == models.NatalChart.id)
            .where(
                models.NatalReport.generation_id == generation_id,
                models.NatalChart.profile_id == profile_id,
                models.NatalChart.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_generation_for_user(
        self, *, generation_id: uuid.UUID, user_id: uuid.UUID
    ) -> models.NatalReportGeneration | None:
        """Return one generation status row only when owned by the user."""

        result = await self.session.execute(
            select(models.NatalReportGeneration).where(
                models.NatalReportGeneration.generation_id == generation_id,
                models.NatalReportGeneration.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def get_generation(self, generation_id: uuid.UUID) -> models.NatalReportGeneration | None:
        """Return one generation status row by id for worker-owned transitions."""

        result = await self.session.execute(
            select(models.NatalReportGeneration).where(models.NatalReportGeneration.generation_id == generation_id)
        )
        return result.scalar_one_or_none()

    async def get_latest_report_for_profile(
        self, *, profile_id: uuid.UUID, user_id: uuid.UUID
    ) -> models.NatalReport | None:
        """Prefer the active publication, then a completed V2, then legacy progress."""
        active_report = await self.get_active_report_for_profile(profile_id=profile_id, user_id=user_id)
        if active_report is not None:
            return active_report
        result = await self.session.execute(
            select(models.NatalReport)
            .join(models.NatalChart, models.NatalReport.chart_id == models.NatalChart.id)
            .where(
                models.NatalChart.profile_id == profile_id,
                models.NatalChart.user_id == user_id,
            )
            .order_by(
                models.NatalReport.status.in_(("complete", "ready")).desc(),
                models.NatalReport.version.desc(),
                models.NatalReport.created_at.desc(),
            )
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def get_active_report_for_profile(
        self, *, profile_id: uuid.UUID, user_id: uuid.UUID
    ) -> models.NatalReport | None:
        """Return the owner-scoped active report pointer for a profile."""
        result = await self.session.execute(
            select(models.NatalReport)
            .join(ProfileActiveNatalReport, ProfileActiveNatalReport.report_id == models.NatalReport.id)
            .join(models.NatalChart, models.NatalChart.id == models.NatalReport.chart_id)
            .where(
                models.NatalChart.user_id == user_id,
                models.NatalChart.profile_id == profile_id,
                ProfileActiveNatalReport.profile_id == profile_id,
                ProfileActiveNatalReport.user_id == user_id,
            )
        )
        return result.scalar_one_or_none()

    async def activate_report(self, *, profile_id: uuid.UUID, user_id: uuid.UUID, report_id: uuid.UUID) -> None:
        """Atomically insert or switch one profile's active report pointer."""
        statement = insert(ProfileActiveNatalReport).values(
            id=uuid.uuid4(), profile_id=profile_id, user_id=user_id, report_id=report_id
        )
        await self.session.execute(
            statement.on_conflict_do_update(
                constraint="uq_profile_active_natal_reports_profile",
                set_={"user_id": user_id, "report_id": report_id, "updated_at": func.now()},
            )
        )

    async def next_report_version_for_profile(self, *, profile_id: uuid.UUID, user_id: uuid.UUID) -> int:
        """Serialize report versions across every chart lineage for a profile."""
        profile = await self.session.scalar(
            select(PersonProfile)
            .where(PersonProfile.id == profile_id, PersonProfile.user_id == user_id)
            .with_for_update()
        )
        if profile is None:
            raise ValueError("Profile not found")
        current = await self.session.scalar(
            select(func.max(models.NatalReport.version))
            .join(models.NatalChart, models.NatalReport.chart_id == models.NatalChart.id)
            .where(models.NatalChart.profile_id == profile_id, models.NatalChart.user_id == user_id)
        )
        return int(current or 0) + 1

    async def get_latest_report_for_chart(self, chart_id: uuid.UUID) -> models.NatalReport | None:
        """Return the newest versioned v2 report artifact for one chart."""
        result = await self.session.execute(
            select(models.NatalReport)
            .where(models.NatalReport.chart_id == chart_id)
            .order_by(models.NatalReport.version.desc(), models.NatalReport.created_at.desc())
            .limit(1)
        )
        return result.scalar_one_or_none()

    async def admit_self_job(
        self,
        *,
        user_id: uuid.UUID,
        profile_id: uuid.UUID,
        snapshot_id: uuid.UUID,
        request_id: uuid.UUID,
        policy: dict[str, Any],
        quota: int | None,
        predecessor: uuid.UUID | None = None,
    ) -> uuid.UUID:
        """Reserve one owner allowance and enqueue atomically in the caller's transaction."""
        numbers = {"seconds", "calls", "parallel", "lease", "input_bytes", "attempts"}
        labels = {"prompt", "model"}
        if policy.get("prompt") in five.PROMPTS and "editor" not in policy:
            raise ValueError("invalid_policy")
        if policy.get("prompt") in expert.PROMPTS:
            budget = policy.get("calls")
            if type(budget) is not int or budget not in ((2, 3, 4) if policy["prompt"] == expert.REPAIR else (2,)):
                raise ValueError("invalid_policy")
            if (
                policy.get("editor"),
                policy.get("fallback"),
                policy.get("parser"),
                policy.get("parallel"),
                policy.get("attempts"),
            ) != ("proof_v2", "checked_original", "self_md_v2", 1, 1):
                raise ValueError("invalid_policy")
            labels.update(("editor", "fallback", "parser"))
        elif "editor" in policy:
            if policy["editor"] != "self_edit_v1" or policy.get("prompt") not in (*PORTRAIT_PROMPTS, *five.PROMPTS):
                raise ValueError("invalid_policy")
            labels.add("editor")
        policy = dict(policy)
        if (
            policy.keys() != numbers | labels
            or any(type(policy[k]) is not int or policy[k] <= 0 for k in numbers)
            or any(not isinstance(policy[k], str) or not policy[k].strip() for k in labels)
        ):
            raise ValueError("invalid_policy")
        # Historical drafts may be upgrade sources, but are never publication pins.
        if predecessor is not None:
            policy["predecessor"] = str(predecessor)
        # Serialize across profiles, without upgrading any FK KEY SHARE locks.
        owner = (
            await self.session.execute(
                select(User.is_active, User.is_verified).where(User.id == user_id).with_for_update(key_share=True)
            )
        ).one_or_none()
        if owner is None:
            raise ValueError("profile_owner_mismatch")
        debit, job, edition = models.SelfQuotaDebitV3, models.SelfJobV3, models.SelfEditionV3
        existing = await self.session.scalar(
            select(debit.edition_id).where(debit.user_id == user_id, debit.request_id == request_id)
        )
        plan = list(expert.STAGES) if policy["prompt"] in expert.PROMPTS else [topic.key for topic in SELF_V3]
        if existing is not None:
            saved = await self.session.scalar(
                select(job.policy)
                .join(edition, edition.id == job.edition_id)
                .where(
                    job.edition_id == existing,
                    job.user_id == user_id,
                    job.profile_id == profile_id,
                    edition.snapshot_id == snapshot_id,
                    edition.request_id == request_id,
                    edition.plan_version == "self_v3",
                    edition.plan == plan,
                )
            )
            if saved is None or {k: v for k, v in saved.items() if k != "publication"} != policy:
                raise ValueError("request_conflict")
            return existing
        if not settings.self_v3_write_enabled:
            raise ValueError("self_v3_write_disabled")
        if quota is not None:
            used = await self.session.scalar(select(func.count()).select_from(debit).where(debit.user_id == user_id))
            if type(quota) is not int or (used or 0) >= quota:
                raise ValueError("quota_exhausted")
        edition_id = await self.create_self_candidate(
            user_id=user_id,
            profile_id=profile_id,
            snapshot_id=snapshot_id,
            request_id=request_id,
            plan_version="self_v3",
            plan=plan,
        )
        # A private generation without a verified principal is never publishable.
        # Never reconstruct this expectation on retry or on worker restart.
        if owner.is_active and owner.is_verified:
            from app.modules.astrotype_v2.self_publication import publication_pin

            policy["publication"] = await publication_pin(self, user_id, profile_id, snapshot_id)
        self.session.add(debit(user_id=user_id, request_id=request_id, edition_id=edition_id))
        await self.session.flush()
        self.session.add(
            job(
                user_id=user_id,
                profile_id=profile_id,
                edition_id=edition_id,
                policy=policy,
                deadline=func.clock_timestamp() + timedelta(seconds=policy["seconds"]),
            )
        )
        await self.session.flush()
        return edition_id

    async def claim_self_dispatch(self, *, lease_seconds: int = 30) -> tuple[uuid.UUID, uuid.UUID] | None:
        """Lease one pending outbox entry. Commit before contacting the broker."""
        if lease_seconds <= 0:
            raise ValueError("invalid_dispatch_lease")
        job = models.SelfJobV3
        pending = await self.session.scalar(
            select(job)
            .where(
                job.stop_reason.is_(None) | job.stop_reason.in_(("publication_pending", "editing_pending")),
                job.dispatched_at.is_(None),
                job.dispatch_until.is_(None) | (job.dispatch_until <= func.clock_timestamp()),
            )
            .order_by(job.updated_at, job.id)
            .limit(1)
            .with_for_update(skip_locked=True)
            .execution_options(populate_existing=True)
        )
        if pending is None or not settings.self_v3_write_enabled:
            return None
        token = uuid.uuid4()
        pending.dispatch_token = token
        pending.dispatch_until = func.clock_timestamp() + timedelta(seconds=lease_seconds)
        await self.session.flush()
        return pending.edition_id, token

    async def ack_self_dispatch(self, edition_id: uuid.UUID, token: uuid.UUID) -> bool:
        """Acknowledge broker acceptance only for this delivery, not a later retry."""
        if token.version != 4:  # A parked wake has a nil UUID, not a publisher lease.
            return False
        job = models.SelfJobV3
        result = await self.session.scalar(
            update(job)
            .where(
                job.edition_id == edition_id,
                job.dispatch_token == token,
                job.dispatch_until > func.clock_timestamp(),
                # Until the switch commits, expiry must redeliver even an acknowledged delivery.
                job.stop_reason.is_distinct_from("publication_pending"),
                job.stop_reason.is_distinct_from("editing_pending"),
            )
            .values(dispatch_token=None, dispatch_until=None, dispatched_at=func.clock_timestamp())
            .returning(job.id)
            .execution_options(synchronize_session=False)
        )
        return result is not None

    async def requeue_self_job(self, edition_id: uuid.UUID, *, token: uuid.UUID | None = None) -> bool:
        """Worker retries invalidate even an in-flight ack. Broker failures must pass their token."""
        if token is not None and token.version != 4:
            return False
        job = models.SelfJobV3
        stmt = update(job).where(job.edition_id == edition_id, job.stop_reason.is_(None))
        if token is not None:
            stmt = stmt.where(job.dispatch_token == token)
        result = await self.session.scalar(
            stmt.values(dispatch_token=None, dispatch_until=None, dispatched_at=None)
            .returning(job.id)
            .execution_options(synchronize_session=False)
        )
        return result is not None

    async def dispatch_self_job(
        self, send: Callable[[uuid.UUID], Awaitable[None]], *, lease_seconds: int = 30
    ) -> uuid.UUID | None:
        """Use a fresh session. Delivery is at least once; worker claims fence duplicate messages."""
        async with self.session.begin():
            claim = await self.claim_self_dispatch(lease_seconds=lease_seconds)
        if claim is None:
            return None
        edition_id, token = claim
        try:
            await send(edition_id)
        except Exception:
            async with self.session.begin():
                await self.requeue_self_job(edition_id, token=token)
            raise
        async with self.session.begin():
            await self.ack_self_dispatch(edition_id, token)
        return edition_id

    async def create_self_candidate(
        self,
        *,
        user_id: uuid.UUID,
        profile_id: uuid.UUID,
        snapshot_id: uuid.UUID,
        request_id: uuid.UUID,
        plan_version: str,
        plan: list[str],
    ) -> uuid.UUID:
        """Serialize creation per owned profile. No insert into either visible report path."""
        # FK checks for freshly flushed snapshots already hold KEY SHARE on this row.
        # NO KEY UPDATE serializes creators without deadlocking their FK locks.
        profile = await self.session.scalar(
            select(PersonProfile.id)
            .where(PersonProfile.id == profile_id, PersonProfile.user_id == user_id)
            .with_for_update(key_share=True)
        )
        if profile is None:
            raise ValueError("profile_owner_mismatch")
        edition = models.SelfEditionV3
        existing = (
            await self.session.execute(
                select(edition.id, edition.snapshot_id, edition.plan_version, edition.plan).where(
                    edition.profile_id == profile_id, edition.user_id == user_id, edition.request_id == request_id
                )
            )
        ).one_or_none()
        if existing is not None:
            if (existing.snapshot_id, existing.plan_version, existing.plan) != (snapshot_id, plan_version, plan):
                raise ValueError("request_conflict")
            return cast(uuid.UUID, existing.id)
        if not settings.self_v3_write_enabled:
            raise ValueError("self_v3_write_disabled")
        snapshot = models.SelfSnapshotV3
        source = await self.session.scalar(
            select(snapshot)
            .where(snapshot.id == snapshot_id, snapshot.user_id == user_id, snapshot.profile_id == profile_id)
            .with_for_update(read=True)
            .execution_options(populate_existing=True)
        )
        if source is None:
            raise ValueError("snapshot_owner_mismatch")
        latest = await self.session.scalar(select(func.max(edition.version)).where(edition.profile_id == profile_id))
        row = edition.from_snapshot(
            source,
            user_id=user_id,
            profile_id=profile_id,
            request_id=request_id,
            version=(latest or 0) + 1,
            plan_version=plan_version,
            plan=plan,
        )
        self.session.add(row)
        await self.session.flush()
        return row.id

    async def self_report_profile(self, uid: uuid.UUID, rid: uuid.UUID) -> uuid.UUID:
        """Resolve an already authorized edition without hydrating a chart or report."""
        e, c, r = models.SelfEditionV3, models.NatalChart, models.NatalReport
        stmt = (
            select(e.profile_id)
            .where(e.user_id == uid, e.id == rid)
            .union_all(select(c.profile_id).join(r, r.chart_id == c.id).where(c.user_id == uid, r.id == rid))
        )
        return (await self.session.execute(stmt)).scalar_one()

    async def self_history(self, uid: uuid.UUID, pid: uuid.UUID) -> list[dict[str, Any]]:
        """History excludes unpublished candidates. Both edition families use saved timestamps."""
        c, r, p = models.NatalChart, models.NatalReport, models.SelfPublicationV3
        old = await self.session.execute(
            select(r.id, r.created_at).join(c, c.id == r.chart_id).where(c.user_id == uid, c.profile_id == pid)
        )
        new = await self.session.execute(
            select(p.edition_id, p.created_at).where(p.user_id == uid, p.profile_id == pid)
        )
        return [
            dict(report_id=str(rid), narrative_version=version, created_at=created.isoformat())
            for version, rows in (("self_v3", new), ("self_v2", old))
            for rid, created in rows
        ]

    async def get_self_publication(
        self, *, user_id: uuid.UUID, profile_id: uuid.UUID, include_unfinished: bool = False
    ) -> uuid.UUID | None:
        """Resolve an explicit V3 publication or the previous V2 choice; never a V3 candidate."""
        pointer = models.SelfActiveV3
        active = await self.session.scalar(
            select(pointer.edition_id).where(pointer.user_id == user_id, pointer.profile_id == profile_id)
        )
        if active is not None:
            return active
        # Same V2 precedence as get_latest_report_for_profile, without loading prose.
        report, chart, legacy = models.NatalReport, models.NatalChart, ProfileActiveNatalReport
        query = (
            select(report.id, report.status)
            .join(chart, chart.id == report.chart_id)
            .join(PersonProfile, PersonProfile.id == chart.profile_id)
            .where(chart.user_id == user_id, PersonProfile.user_id == user_id, chart.profile_id == profile_id)
        )
        old = (
            await self.session.execute(
                query.join(legacy, legacy.report_id == report.id).where(
                    legacy.user_id == user_id, legacy.profile_id == profile_id
                )
            )
        ).one_or_none()
        if old is None:
            old = (
                await self.session.execute(
                    query.order_by(
                        report.status.in_(("complete", "ready")).desc(), report.version.desc(), report.created_at.desc()
                    ).limit(1)
                )
            ).one_or_none()
        return cast(uuid.UUID, old.id) if old and (include_unfinished or old.status in {"complete", "ready"}) else None

    async def load_self_edition(
        self, *, user_id: uuid.UUID, profile_id: uuid.UUID, edition_id: uuid.UUID
    ) -> StoredSelfEdition | None:
        e, s = models.SelfEditionV3, models.SelfSnapshotV3
        stmt = (
            select(
                e.id,
                e.snapshot_id,
                e.version,
                e.narrative_version,
                e.plan_version,
                e.plan,
                s.source_revision,
                s.engine_version,
                s.rules_version,
                s.chart,
                s.facts,
                s.limitations,
            )
            .join_from(e, s)
            .where(e.id == edition_id, e.profile_id == profile_id, e.user_id == user_id)
        )
        row = (await self.session.execute(stmt)).one_or_none()
        if row is None:
            return None
        return StoredSelfEdition(
            edition_id=row.id,
            snapshot_id=row.snapshot_id,
            version=row.version,
            narrative_version=row.narrative_version,
            plan_version=row.plan_version,
            plan=tuple(row.plan),
            source_revision=row.source_revision,
            engine_version=row.engine_version,
            rules_version=row.rules_version,
            chart=row.chart,
            facts=row.facts,
            limitations=tuple(row.limitations),
        )

    async def _synthesis_prompt(self, edition_id: uuid.UUID) -> str:
        job = models.SelfJobV3
        policy = await self.session.scalar(select(job.policy).where(job.edition_id == edition_id))
        # Early E29 editions predate durable jobs; only their original schema is valid.
        if policy is None:
            return "self_chapter_v3_initial"
        return str(policy["prompt"])

    async def save_self_synthesis(
        self,
        *,
        user_id: uuid.UUID,
        profile_id: uuid.UUID,
        edition_id: uuid.UUID,
        attempt_id: uuid.UUID,
        accepted: AcceptedSelf,
    ) -> None:
        edition = await self.load_self_edition(user_id=user_id, profile_id=profile_id, edition_id=edition_id)
        if edition is None:
            raise ValueError("missing_self_edition")
        packet = self_packet(
            edition.snapshot_id,
            edition.facts,
            edition.limitations,
            scope=accepted.packet.scope,
            proof_snapshot=edition.chart,
        )
        validated = accept_self(
            packet, json.loads(accepted.synthesis_json), prompt=await self._synthesis_prompt(edition_id)
        )
        if accepted != validated or (edition.plan_version, edition.plan) != (
            validated.plan.version,
            validated.plan.keys,
        ):
            raise ValueError("self_synthesis_mismatch")
        self.session.add(
            models.SelfSynthesisV3(
                user_id=user_id,
                profile_id=profile_id,
                edition_id=edition_id,
                attempt_id=attempt_id,
                stage="synthesis",
                chapter_key="",
                scope=packet.scope,
                synthesis=json.loads(validated.synthesis_json),
                outline=json.loads(validated.plan.freeze()),
                references_map=packet.refs,
            )
        )
        await self.session.flush()

    async def load_self_synthesis(
        self, *, user_id: uuid.UUID, profile_id: uuid.UUID, edition_id: uuid.UUID
    ) -> AcceptedSelf | None:
        table = models.SelfSynthesisV3
        row = (
            await self.session.execute(
                select(table.scope, table.synthesis, table.outline, table.references_map).where(
                    table.edition_id == edition_id, table.profile_id == profile_id, table.user_id == user_id
                )
            )
        ).one_or_none()
        if row is None:
            return None
        edition = await self.load_self_edition(user_id=user_id, profile_id=profile_id, edition_id=edition_id)
        if edition is None:
            return None
        packet = self_packet(
            edition.snapshot_id, edition.facts, edition.limitations, scope=row.scope, proof_snapshot=edition.chart
        )
        plan = restore_self_outline(json.dumps(row.outline).encode())
        accepted = accept_self(packet, row.synthesis, prompt=await self._synthesis_prompt(edition_id))
        if (
            packet.refs != row.references_map
            or plan != accepted.plan
            or (edition.plan_version, edition.plan) != (plan.version, plan.keys)
        ):
            raise ValueError("self_synthesis_mismatch")
        return accepted
