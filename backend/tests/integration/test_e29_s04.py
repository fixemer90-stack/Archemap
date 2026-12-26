"""E29 storage: scoped synthetic rows only."""

from __future__ import annotations

from datetime import date
from uuid import UUID, uuid4

import pytest
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.astrotype_v2 import models as m
from app.modules.profiles.models import PersonProfile
from app.modules.users.models import User


async def owner(db: AsyncSession) -> tuple[UUID, UUID]:
    user = User(
        id=uuid4(),
        email=f"{uuid4()}@example.invalid",
        hashed_password=uuid4().hex,
        name="Synthetic",
        account_tier="plus",
    )
    db.add(user)
    await db.flush()
    profile = PersonProfile(
        id=uuid4(),
        user_id=user.id,
        name="Synthetic",
        birth_date=date(2000, 1, 1),
        birth_place="Test",
        latitude=50.0,
        longitude=10.0,
        timezone="UTC",
    )
    db.add(profile)
    await db.flush()
    return user.id, profile.id


def snapshot(pair: tuple[UUID, UUID]) -> m.SelfSnapshotV3:
    return m.SelfSnapshotV3(
        id=uuid4(),
        user_id=pair[0],
        profile_id=pair[1],
        source_revision=str(uuid4()),
        engine_version="fixture",
        rules_version="self_signals_v1",
        chart={"zone": "UTC"},
        facts={"Moon.sign": "Leo"},
        limitations=["Moon.house"],
    )


def edition(source: m.SelfSnapshotV3, version: int = 1) -> m.SelfEditionV3:
    return m.SelfEditionV3.from_snapshot(
        source,
        user_id=source.user_id,
        profile_id=source.profile_id,
        version=version,
        request_id=uuid4(),
        plan_version="plan-v1",
        plan=["core", "mind"],
    )


@pytest.mark.usefixtures("_setup_database")
async def test_e29_04_01_identity(db_session: AsyncSession) -> None:
    db = db_session
    one, two = await owner(db), await owner(db)
    first, second, foreign = snapshot(one), snapshot(one), snapshot(two)
    db.add_all([first, second, foreign])
    await db.flush()
    a, b = edition(first), edition(second, 2)
    assert a.id and b.id and a.id != b.id and a.snapshot_id != b.snapshot_id
    db.add_all([a, b])
    await db.flush()
    with pytest.raises(ValueError, match="snapshot_owner"):
        m.SelfEditionV3.from_snapshot(
            foreign, user_id=one[0], profile_id=one[1], version=3, request_id=uuid4(), plan_version="v1", plan=["core"]
        )
    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            forged = edition(first, 3)
            forged.snapshot_id = foreign.id
            db.add(forged)
            await db.flush()
    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            db.add(snapshot((two[0], one[1])))
            await db.flush()
