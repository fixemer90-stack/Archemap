"""Self V3 rollout: real API, private socket-only PostgreSQL and intercepted sends."""

from uuid import UUID, uuid4

import pytest
from sqlalchemy import func, select

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.self_jobs import Jobs
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s09_switch import Interrupted, active, admit, generate, setup


@pytest.mark.parametrize("stop_at", ["pending", "last_result"])
async def test_e29_14_07_shutoff_fences_publication(sessions: Sessions, stop_at: str) -> None:
    from app.modules.astrotype_v2.self_cutover import transition

    async def pause() -> None:
        async with sessions.begin() as db:
            await transition(db, expected_epoch=2, target="paused")

    source, old, accepted = await setup(sessions)
    eid = await admit(sessions, source, uuid4())

    async with sessions.begin() as db:
        await transition(db, expected_epoch=0, target="draining")
        await transition(db, expected_epoch=1, target="v3_only")

    class Delayed(Interrupted):
        completed = 0

        async def finish(self, eid: UUID, key: str, token: UUID, result: ll.SelfChapter | ll.AcceptedSelf) -> bool:
            if key:
                self.completed += 1
            if self.completed == len(accepted.plan.keys) and stop_at == "last_result":
                await pause()
            return await super().finish(eid, key, token, result)

    with pytest.raises(InterruptedError):
        await generate(sessions, eid, accepted, jobs=Delayed(sessions))
    if stop_at == "pending":
        await pause()
        await Jobs(sessions).publish(eid)
    async with sessions.begin() as db:
        await transition(db, expected_epoch=3, target="v3_only")
    await Jobs(sessions).publish(eid)
    assert await active(sessions, source) == old
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(m.SelfChapterV3)) == len(accepted.plan.keys)
        assert await db.scalar(select(m.SelfJobV3.stop_reason)) == "publication_rejected"
