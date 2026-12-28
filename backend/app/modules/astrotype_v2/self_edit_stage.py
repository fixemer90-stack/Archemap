"""Editorial transactions. Never hold a session open across provider I/O."""

from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.self_editor import load_manuscript


async def checkpoint(db: AsyncSession, ed: m.SelfEditionV3, job: m.SelfJobV3) -> None:
    scope = dict(user_id=ed.user_id, profile_id=ed.profile_id, edition_id=ed.id)
    try:
        source = await load_manuscript(db, **scope)
    except ValueError:
        job.stop_reason = "publication_rejected"
        return
    db.add(
        m.SelfEditV1(
            **scope, snapshot_id=ed.snapshot_id, digest=source.digest, version=job.policy["editor"], status="pending"
        )
    )
    job.stop_reason = "editing_pending"
