"""Periodic refinement reconciliation. The Self V3 outbox owns all delivery."""

from collections.abc import Callable
from datetime import datetime
from typing import Any

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.astrotype_v2.self_cutover import self_mode


async def dispatch_pending_birth_data_revisions(
    session: AsyncSession,
    *,
    limit: int = 100,
    sender: Callable[..., Any] | None = None,
    now: datetime | None = None,
) -> tuple[int, int]:
    """Keep the scheduler/replay contract without claiming or sending legacy work."""
    if await self_mode(session) in {"paused", "v3_only"}:
        from app.modules.profiles.self_refinement import reconcile_refinements

        await reconcile_refinements(session, limit)
        await session.commit()
    return 0, 0
