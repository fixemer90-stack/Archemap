"""Local-only rollback drill: real publications, an outstanding response and worker redelivery."""

from uuid import uuid4

import httpx
import pytest
import respx
from sqlalchemy import select

from app.config import settings
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.astrotype_v2.self_reader import self_response
from tests.integration.test_e29_s04 import private_pg as private_pg
from tests.integration.test_e29_s08_worker import URL, Factory, key_of, provider, reply
from tests.integration.test_e29_s08_worker import factory as factory
from tests.integration.test_e29_s08_worker import worker_url as worker_url
from tests.integration.test_e29_s09_switch import active, admit, generate, setup
from workers.tasks.self_jobs import run_self_job


@pytest.mark.parametrize("resume_before_reply", [False, True])
@pytest.mark.parametrize("restore_v3", [False, True])
async def test_e29_13_08_rollback(
    factory: Factory, monkeypatch: pytest.MonkeyPatch, restore_v3: bool, resume_before_reply: bool
) -> None:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    source, legacy, accepted = await setup(factory)
    uid, pid = source.user_id, source.profile_id
    previous = legacy
    if restore_v3:
        previous = await admit(factory, source, uuid4())
        await generate(factory, previous, accepted, label="Previous")
    assert await active(factory, source) == previous
    # Both jobs expect the same predecessor. Restoring it makes a stale pin match again.
    late = await admit(factory, source, uuid4())
    current = await admit(factory, source, uuid4())
    await generate(factory, current, accepted, label="Current")
    assert await active(factory, source) == current
    requests: list[str] = []

    async def delayed(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        requests.append(key)
        response = reply(request, accepted, key, f"Late {key}.")
        if len(requests) == len(accepted.plan.keys) + 1:
            monkeypatch.setattr(settings, "self_v3_write_enabled", False)
            # Isolated operator transaction. No permanent endpoint, schema rollback or deletion of reports.
            async with factory.begin() as db:
                job = (
                    await db.scalars(
                        select(m.SelfJobV3).filter_by(user_id=uid, profile_id=pid, edition_id=late).with_for_update()
                    )
                ).one()
                job.stop_reason = "publication_rejected"
                pointer = (
                    await db.scalars(
                        select(m.SelfActiveV3)
                        .filter_by(user_id=uid, profile_id=pid, edition_id=current)
                        .with_for_update()
                    )
                ).one()
                if restore_v3:
                    pointer.edition_id = previous
                else:
                    await db.delete(pointer)
                await db.flush()
                if await AstrotypeV2Repository(db).get_self_publication(user_id=uid, profile_id=pid) != previous:
                    raise ValueError("unexpected_previous_publication")
            if resume_before_reply:
                monkeypatch.setattr(settings, "self_v3_write_enabled", True)
        return response

    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=delayed)
        await run_self_job(late, Jobs(factory), provider())
        assert len(requests) == len(accepted.plan.keys) + 1
        assert await active(factory, source) == previous
        for enabled in (False, True):
            monkeypatch.setattr(settings, "self_v3_write_enabled", enabled)
            await run_self_job(late, Jobs(factory), provider())
            assert await active(factory, source) == previous
        assert route.call_count == len(accepted.plan.keys) + 1
    monkeypatch.setattr(settings, "self_v3_write_enabled", False)
    async with factory() as db:
        old = await AstrotypeV2Repository(db).get_report_for_user(user_id=uid, profile_id=pid, report_id=legacy)
        assert old and old.narrative_payload == {"sections": [{"body": "original"}]}
        published = {current: "Current"}
        if restore_v3:
            published[previous] = "Previous"
        assert set(await db.scalars(select(m.SelfPublicationV3.edition_id).filter_by(profile_id=pid))) == set(published)
        assert set(await db.scalars(select(m.SelfEditionV3.id).filter_by(profile_id=pid))) == {*published, late}
        assert set(await db.scalars(select(m.SelfChapterV3.chapter_key).filter_by(edition_id=late))) == set(
            accepted.plan.keys
        )
        for eid, label in published.items():
            detail = await self_response(db, uid, eid, "detail")
            sections = detail["report"]["narrative_payload"]["sections"]
            assert [s["body"] for s in sections] == [f"{label} {key}." for key in accepted.plan.keys]
