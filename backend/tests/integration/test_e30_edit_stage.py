import asyncio
import json
from pathlib import Path
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from sqlalchemy import func, select, update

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
from tests.integration.test_e29_s08_worker import POLICY, URL, provider
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_progress import BASE, login
from tests.integration.test_e29_s09_switch import setup
from tests.integration.test_e29_s11 import pages
from tests.unit.test_astrotype_v2.test_e30_s01 import portrait
from workers.tasks.self_jobs import run_self_job


async def ready(factory: Sessions, calls: int = 12, prompt: str = "self_chapter_v3_portrait") -> UUID:
    source, _, _ = await setup(factory)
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


def response() -> dict[str, object]:
    edit = dict(version="self_edit_v1", changes=[dict(key="action", before="Original", after="Revised")])
    return dict(
        choices=[dict(finish_reason="stop", message=dict(content=json.dumps(edit)))],
        usage=dict(prompt_tokens=500, completion_tokens=30, total_tokens=530),
    )


@pytest.mark.parametrize("revision", ["self_chapter_v3_portrait", "self_chapter_v3_portrait2"])
async def test_edit_once(
    revision: str, tmp_path: Path, sessions: Sessions, client: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    from unittest.mock import AsyncMock

    eid = await ready(sessions, prompt=revision)
    await login(client, sessions, eid)
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).respond(200, json=response())
        with monkeypatch.context() as before_publish:
            before_publish.setattr(Jobs, "publish", AsyncMock())
            await asyncio.gather(*(run_self_job(eid, Jobs(sessions), provider()) for _ in range(2)))
        assert route.call_count == 1
        system = json.loads(route.calls[0].request.content)["messages"][0]["content"]
        assert ("смысловой разрыв" in system) == revision.endswith("portrait2")
        async with sessions() as db:
            row = await db.scalar(select(m.SelfEditV1).filter_by(edition_id=eid))
            assert (
                row
                and row.status == "accepted"
                and row.patch
                and row.bodies
                and row.bodies["action"] == "Revised action."
            )
            assert row.usage and row.intent_at and row.finished_at
            assert row.usage["http_attempts"] == 1 and row.usage["total_tokens"] == 530
            assert not await db.scalar(select(m.SelfPublicationV3))
        await run_self_job(eid, Jobs(sessions), provider())
        assert route.call_count == 1
    async with sessions() as db:
        assert await db.scalar(select(func.count()).select_from(m.SelfQuotaDebitV3)) == 1
        assert await db.scalar(select(m.SelfActiveV3.edition_id)) == eid
        assert (
            await db.scalar(select(m.SelfChapterV3.body).filter_by(edition_id=eid, chapter_key="action"))
            == "Original action."
        )
        publication = await db.scalar(select(m.SelfPublicationV3.result).filter_by(edition_id=eid))
        assert publication and publication["sections"][5]["body"] == "Revised action."
    detail = await client.get(f"{BASE}/{eid}")
    assert detail.status_code == 200 and detail.json()["report"]["narrative_payload"] == publication
    pdf = await client.get(f"{BASE}/{eid}/pdf")
    assert pdf.status_code == 200
    (tmp_path / "detail.json").write_bytes(detail.content)
    (tmp_path / "edition.pdf").write_bytes(pdf.content)
    text = " ".join(pages(pdf.content))
    assert all(section["body"] in text for section in publication["sections"])
    assert "Revised action." in text and "Original potential." in text and "Original action." not in text


@pytest.mark.parametrize("case", ["budget", "unknown", "paused", "profile"])
async def test_edit_no_replay(sessions: Sessions, case: str, monkeypatch: pytest.MonkeyPatch) -> None:
    from app.config import settings
    from app.modules.profiles.models import PersonProfile

    eid = await ready(sessions, 11 if case == "budget" else 12)
    if case == "profile":
        async with sessions.begin() as db:
            await db.execute(update(PersonProfile).values(name="Changed"))
    if case == "paused":
        monkeypatch.setattr(settings, "self_v3_write_enabled", False)
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        route = mock.post(URL).mock(side_effect=httpx.ReadTimeout("sensitive"))
        for _ in range(2):
            await run_self_job(eid, Jobs(sessions), provider())
        assert route.call_count == int(case == "unknown")
    async with sessions() as db:
        row = await db.scalar(select(m.SelfEditV1))
        assert (
            row
            and row.status
            == {"budget": "failed", "unknown": "unknown", "paused": "pending", "profile": "rejected"}[case]
        )
        assert not await db.scalar(select(m.SelfPublicationV3))


async def test_expired_editor_never_reissues(sessions: Sessions) -> None:
    from app.modules.astrotype_v2.self_edit_stage import intent, settle
    from app.modules.astrotype_v2.self_editor import Decision, Edit

    eid = await ready(sessions)
    claim = await intent(sessions, eid, "mock")
    assert claim
    token, source, _ = claim
    edit = Edit(version="self_edit_v1", changes=[])
    decision = Decision(source.digest, edit, source.bodies)
    await settle(sessions, eid, uuid4(), decision, "", {})
    async with sessions.begin() as db:
        row = await db.scalar(select(m.SelfEditV1))
        assert row and row.status == "sent"
        await db.execute(update(m.SelfEditV1).values(expires=func.clock_timestamp()))
    assert not await intent(sessions, eid, "mock")
    await settle(sessions, eid, token, decision, "", {})
    async with sessions() as db:
        row = await db.scalar(select(m.SelfEditV1))
        assert row and row.status == "unknown" and not row.bodies
        assert not await db.scalar(select(m.SelfPublicationV3))


async def test_edit_admission(sessions: Sessions) -> None:
    from contextlib import nullcontext

    eid = await ready(sessions)
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        route = mock.post(URL).respond(200, json=response())
        await run_self_job(eid, Jobs(sessions), provider(), admission=lambda: nullcontext(False))
        assert not route.called
    async with sessions() as db:
        assert await db.scalar(select(m.SelfEditV1.status)) == "pending"
