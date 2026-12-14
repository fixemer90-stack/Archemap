"""Resolve or explicitly confirm one current, owned natal projection."""

import hmac
from dataclasses import asdict
from datetime import UTC, datetime, time
from math import isfinite
from uuid import UUID
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.chart_engine.chart import build_chart
from app.chart_engine.features import extract_features
from app.config import settings
from app.modules.charts.models import ChartSnapshot
from app.modules.charts.service import ENGINE_VERSION, _chart_to_dict
from app.modules.profiles.models import PersonProfile
from app.modules.tarot.guidebook import canonical_json_bytes
from app.modules.tarot.models import TarotContext
from app.modules.tarot.projection import NatalProjectionError, project_natal
from app.modules.users.models import User


class ContextUnavailableError(ValueError):
    """The safe confirmation cache is not configured."""


def birth_facts(profile: PersonProfile) -> dict[str, object]:
    return {
        "date": profile.birth_date.isoformat(),
        "time": profile.birth_time.isoformat() if profile.birth_time else None,
        "time_accuracy": profile.birth_time_accuracy,
        "place": profile.birth_place,
        "latitude": profile.latitude,
        "longitude": profile.longitude,
        "timezone": profile.timezone,
    }


def _digest(profile: PersonProfile) -> bytes | None:
    secret = settings.TAROT_CONTEXT_HMAC_KEY
    key = secret.get_secret_value().encode("utf-8") if secret else b""
    version = settings.TAROT_CONTEXT_HMAC_KEY_VERSION
    if len(key) < 32 or not version.strip() or not all(isfinite(x) for x in (profile.latitude, profile.longitude)):
        return None
    payload = {
        "scope": "e27/profile-context/v1",
        "owner": str(profile.user_id),
        "profile": str(profile.id),
        "key_version": version,
        "engine": ENGINE_VERSION,
        "birth": birth_facts(profile),
    }
    return hmac.digest(key, canonical_json_bytes(payload), "sha256")


def _matches(cache: TarotContext | None, digest: bytes | None) -> bool:
    return (
        cache is not None
        and digest is not None
        and cache.source_key_version == settings.TAROT_CONTEXT_HMAC_KEY_VERSION
        and cache.engine_version == ENGINE_VERSION
        and hmac.compare_digest(cache.source_digest, digest)
    )


async def resolved_context(db: AsyncSession, profile: PersonProfile) -> dict[str, object] | None:
    """Read only; do not use partial snapshots, merge sources, or recalculate on GET."""
    cache = await db.get(TarotContext, (profile.user_id, profile.id))
    if cache is not None and _matches(cache, _digest(profile)):
        return cache.natal
    facts = birth_facts(profile)
    snapshots = await db.scalars(
        select(ChartSnapshot)
        .where(ChartSnapshot.profile_id == profile.id, ChartSnapshot.user_id == profile.user_id)
        .order_by(ChartSnapshot.created_at.desc(), ChartSnapshot.id.desc())
    )
    for snapshot in snapshots:
        if snapshot.birth_data != facts:
            continue
        try:
            return dict(project_natal(snapshot.chart_data, snapshot.features, profile.birth_time_accuracy))
        except NatalProjectionError:
            continue
    return None


async def confirm_context(db: AsyncSession, owner: UUID, profile_id: UUID) -> bool:
    """Lock user then profile before recalculating and storing only the projection."""
    user_id = await db.scalar(
        select(User.id).where(User.id == owner, User.is_active, User.is_verified).with_for_update()
    )
    if user_id is None:
        return False
    profile = await db.scalar(
        select(PersonProfile)
        .where(PersonProfile.id == profile_id, PersonProfile.user_id == owner)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if profile is None:
        return False
    await rebuild_context(db, profile)
    return True


async def rebuild_context(db: AsyncSession, profile: PersonProfile) -> dict[str, object]:
    """Recalculate under the caller's owner and profile locks, without committing."""
    if not (-90 <= profile.latitude <= 90 and -180 <= profile.longitude <= 180):
        raise NatalProjectionError("Invalid profile coordinates")
    if profile.birth_time is None and profile.birth_time_accuracy != "unknown":
        raise NatalProjectionError("Missing time for the declared accuracy")
    digest = _digest(profile)
    if digest is None:
        raise ContextUnavailableError("Tarot confirmation cache is not configured")
    cache = await db.get(TarotContext, (profile.user_id, profile.id))
    if cache is not None and _matches(cache, digest):
        return cache.natal
    try:
        zone = ZoneInfo(profile.timezone)
        local = datetime.combine(profile.birth_date, profile.birth_time or time(12), tzinfo=zone)
        chart = build_chart(
            birth_datetime=local.astimezone(UTC),
            latitude=profile.latitude,
            longitude=profile.longitude,
            timezone_name=profile.timezone,
            house_system="P",
        )
        natal = dict(project_natal(_chart_to_dict(chart), asdict(extract_features(chart)), profile.birth_time_accuracy))
    except (ValueError, ZoneInfoNotFoundError, OverflowError):
        raise NatalProjectionError("Cannot confirm natal data for this profile") from None
    if cache is None:
        db.add(
            TarotContext(
                user_id=profile.user_id,
                profile_id=profile.id,
                source_digest=digest,
                source_key_version=settings.TAROT_CONTEXT_HMAC_KEY_VERSION,
                engine_version=ENGINE_VERSION,
                natal=natal,
            )
        )
    else:
        cache.source_digest = digest
        cache.source_key_version = settings.TAROT_CONTEXT_HMAC_KEY_VERSION
        cache.engine_version = ENGINE_VERSION
        cache.natal = natal
        cache.updated_at = datetime.now(UTC)
    await db.flush()
    return natal
