"""Database authority for Self writes. Run transitions in a dedicated transaction."""

from typing import Literal, cast

from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.astrotype_v2.models import self_generation_control as control

SelfMode = Literal["legacy", "draining", "v3_only", "paused"]
_NEXT = {"legacy": "draining", "draining": "v3_only", "v3_only": "paused", "paused": "v3_only"}


async def state(db: AsyncSession, *, exclusive: bool = False) -> tuple[SelfMode, int]:
    row = (await db.execute(select(control.c.mode, control.c.epoch).with_for_update(read=not exclusive))).one()
    if row.mode not in _NEXT:
        raise ValueError("unknown_self_mode")
    return cast(SelfMode, row.mode), row.epoch


async def self_mode(db: AsyncSession) -> SelfMode:
    """Hold shared admission until commit/rollback. Reacquire after every checkpoint."""
    return (await state(db))[0]


async def transition(db: AsyncSession, *, expected_epoch: int, target: str) -> None:
    await db.execute(text("SET LOCAL synchronous_commit = on"))
    current, epoch = await state(db, exclusive=True)
    if expected_epoch != epoch or _NEXT[current] != target:
        raise ValueError("invalid_self_transition")
    await db.execute(update(control).where(control.c.singleton.is_(True)).values(mode=target, epoch=epoch + 1))
