from uuid import UUID, uuid4

from sqlalchemy import select

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.astrotype_v2.self_reader import self_response
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import POLICY
from tests.integration.test_e29_s09_switch import setup
from tests.unit.test_astrotype_v2.test_e30_s01 import portrait


async def ready(factory: Sessions, calls: int = 12) -> UUID:
    source, _, _ = await setup(factory)
    prompt = "self_chapter_v3_portrait"
    async with factory.begin() as db:
        eid = await AstrotypeV2Repository(db).admit_self_job(
            user_id=source.user_id,
            profile_id=source.profile_id,
            snapshot_id=source.id,
            request_id=uuid4(),
            quota=1,
            policy={**POLICY, "prompt": prompt, "calls": calls, "editor": "self_edit_v1"},
        )
    jobs = Jobs(factory)
    token = await jobs.claim(eid, "")
    assert token
    req = await jobs.intent(eid, "", token)
    assert req and isinstance(req.source, SelfPacket)
    accepted = ll.accept_self(req.source, portrait(req.source), prompt=prompt)
    assert await jobs.finish(eid, "", token, accepted)
    for key in reversed(accepted.plan.keys):
        lease = await jobs.claim(eid, key)
        assert lease and await jobs.intent(eid, key, lease)
        assert await jobs.finish(
            eid, key, lease, ll.SelfChapter(version="self_chapter_v3", key=key, body=f"Original {key}.")
        )
    return eid


async def test_edit_checkpoint(sessions: Sessions) -> None:
    eid = await ready(sessions)
    await Jobs(sessions).publish(eid)
    async with sessions.begin() as db:
        job = await db.scalar(select(m.SelfJobV3).filter_by(edition_id=eid))
        assert job and job.stop_reason == "editing_pending"
        row = await db.scalar(select(m.SelfEditV1).filter_by(edition_id=eid))
        assert row and row.status == "pending" and len(row.digest) == 64
        assert (await self_response(db, job.user_id, eid, "progress"))["status"] == "narrative_generating"
        assert not await db.scalar(select(m.SelfPublicationV3))
        delivery = await AstrotypeV2Repository(db).claim_self_dispatch()
        assert delivery and delivery[0] == eid
        assert not await AstrotypeV2Repository(db).ack_self_dispatch(*delivery)


def test_edit_migration(private_pg: dict[str, str]) -> None:
    from tests.integration.test_e29_s04 import command, fresh, migrate

    env = fresh(private_pg, "edit_roundtrip")
    for target, down, expected in [
        ("head", False, "self_v3_edits"),
        ("e29s140002", True, ""),
        ("head", False, "self_v3_edits"),
    ]:
        migrate(env, target, down=down)
        assert command(env, "psql", "-XAtc", "SELECT to_regclass('self_v3_edits')").strip() == expected
