"""Pilot metrics from synthetic V3 jobs on a private migrated PostgreSQL socket."""

from uuid import uuid4

import httpx
import respx
from sqlalchemy import select

from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.astrotype_v2.self_metrics import self_pilot_metrics
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import URL, key_of, provider, reply
from tests.integration.test_e29_s09_switch import admit, generate, setup
from workers.tasks.self_jobs import run_self_job


async def test_e29_13_06_first_publication_latency(sessions: Sessions) -> None:
    source, _, accepted = await setup(sessions)
    request = uuid4()
    eid = await admit(sessions, source, request)
    async with sessions() as db:
        started = (await db.scalars(select(m.SelfJobV3.created_at).filter_by(edition_id=eid))).one()
        assert source.created_at < started
        assert (await self_pilot_metrics(db, [eid])).text_latencies == ()
    await generate(sessions, eid, accepted)
    async with sessions() as db:
        published = (await db.scalars(select(m.SelfPublicationV3.created_at).filter_by(edition_id=eid))).one()
        assert published > started
        first = await self_pilot_metrics(db, [eid])
        assert first.text_latencies == (published - started,)
    assert await admit(sessions, source, request) == eid
    await Jobs(sessions).publish(eid)
    async with sessions() as db:
        assert await self_pilot_metrics(db, [eid, eid]) == first


async def test_e29_13_07_completion_before_and_after_retry(sessions: Sessions) -> None:
    source, _, accepted = await setup(sessions)
    immediate = await admit(sessions, source, uuid4())
    await generate(sessions, immediate, accepted)
    recovered = await admit(sessions, source, uuid4())
    incomplete = await admit(sessions, source, uuid4())
    cohort = [immediate, recovered, incomplete, recovered]
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        calls.append(key)
        body = "" if key == "desires" and calls.count(key) < 3 else f"Synthetic {key}."
        return reply(request, accepted, key, body)

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        await run_self_job(recovered, Jobs(sessions), provider(), retry_after={})
        async with sessions() as db:
            before = await self_pilot_metrics(db, cohort)
            assert (before.total, before.first_pass, before.completed) == (3, 1, 1)
        await run_self_job(recovered, Jobs(sessions), provider())
    assert calls.count("desires") == 3
    async with sessions() as db:
        after = await self_pilot_metrics(db, cohort)
        assert (after.total, after.first_pass, after.completed) == (3, 1, 2)
        assert len(after.text_latencies) == 2
        subset = await self_pilot_metrics(db, [recovered])
        assert (subset.total, subset.first_pass, subset.completed) == (1, 0, 1)
