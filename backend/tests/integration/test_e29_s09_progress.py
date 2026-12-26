"""Mounted Self reader, intercepted provider and a private migrated database per case."""

from io import BytesIO
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from pypdf import PdfReader
from sqlalchemy import select, update

from app.core.security import create_access_token
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.report_assembler import load_self_payload_v3
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.users.models import User
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import URL, key_of, provider, reply, seed
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_access import legacy
from tests.integration.test_e29_s09_access import sql as sql
from tests.integration.test_e29_s09_switch import admit, setup
from workers.tasks.self_jobs import run_self_job

BASE = "/api/v1/astrotype-v2/reports"


async def login(client: httpx.AsyncClient, sessions: Sessions, eid: UUID) -> m.SelfJobV3:
    async with sessions.begin() as db:
        job = (await db.scalars(select(m.SelfJobV3).where(m.SelfJobV3.edition_id == eid))).one()
        await db.execute(update(User).where(User.id == job.user_id).values(is_verified=True))
        client.cookies.set("access_token", create_access_token(str(job.user_id))[0])
        return job


@pytest.mark.parametrize("outcome", ["first", "upgrade", "publish"])
async def test_e29_09_08_progress(client: httpx.AsyncClient, sessions: Sessions, sql: list[str], outcome: str) -> None:
    if outcome in {"upgrade", "publish"}:
        source, old_id, accepted = await setup(sessions)
        client.cookies.set("access_token", create_access_token(str(source.user_id))[0])
        old_path = f"{BASE}/{old_id}"
        original = (await client.get(old_path)).json()
        assert original["report"]["id"] == str(old_id)
        pdf = await client.get(old_path + "/pdf")
        assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
        eid = await admit(sessions, source, uuid4())
    else:
        eid, accepted = await seed(sessions)
    job = await login(client, sessions, eid)
    detail = f"{BASE}/{eid}"
    calls: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        calls.append(key)
        reject = key == "desires" and (outcome != "publish" or calls.count(key) == 1)
        return reply(request, accepted, key, "" if reject else f"  Synthetic {key}.  ")

    async def observe(status: str, ready: int | None, failed: int | None) -> dict[str, object]:
        sql.clear()
        before = list(calls)
        progress = (await client.get(detail + "/progress")).json()
        assert progress == dict(
            narrative_version="self_v3",
            generation_id=str(job.id),
            report_id=str(eid),
            status=status,
            ready_segments=ready,
            total_segments=10 if ready is not None else None,
            failed_segments=failed,
            can_retry=False,
            error_code="chapter_unavailable" if failed else None,
        )
        result = await client.get(f"{BASE}/generations/{job.id}")
        assert result.json() == {**progress, "links": {"progress": detail + "/progress", "report": detail}}
        result = await client.get(detail)
        assert result.status_code == 200 and result.json()["progress"] == progress
        assert all(
            marker not in result.text
            for marker in (
                "hypothesis",
                "provider",
                "diagnostic",
                "local caveat",
                "references",
                "snapshot",
                'ref"',
                "mock",
                "lease",
                "prompt",
            )
        )
        assert (await client.get(detail)).json() == result.json()
        assert calls == before and all(stmt.startswith("SELECT") for stmt in sql)
        report = result.json()["report"]
        assert report["id"] == str(eid) and report["narrative_version"] == "self_v3" and report["status"] == status
        assert report["deterministic_payload"]["limitations"] == [{"body": "Moon", "unavailable": "house"}]
        assert {"body": "Moon", "property": "sign", "value": "Leo"} in report["deterministic_payload"]["facts"]
        return dict(report)

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        assert (await observe("deterministic_ready", None, None))["narrative_payload"] is None
        await run_self_job(eid, Jobs(sessions), provider(), retry_after={})
        assert calls.count("desires") == 1
        assert (await observe("narrative_generating", 9, 0))["narrative_payload"] is None

        class PausePublication(Jobs):
            async def publish(self, eid: UUID) -> None:
                pass

        await run_self_job(eid, PausePublication(sessions), provider())
        assert (await client.get(detail + "/pdf")).status_code == 409
        if outcome == "publish":
            assert (await observe("narrative_generating", 10, 0))["narrative_payload"] is None
            async with sessions() as db:
                scope = dict(user_id=job.user_id, profile_id=job.profile_id, edition_id=eid)
                payload = await load_self_payload_v3(db, **scope)
            await Jobs(sessions).publish(eid)
            assert (await observe("complete", 10, 0))["narrative_payload"] == payload
            return
        assert calls.count("desires") == 3
        if outcome == "upgrade":
            assert (await client.get(old_path)).json() == original
            current = await client.get(old_path + "/pdf")
            assert current.status_code == 200
            # PDF font subsets and object offsets can vary between renders.
            pages = [page.extract_text() for page in PdfReader(BytesIO(pdf.content)).pages]
            assert pages and "original" in " ".join(pages).lower()
            assert [page.extract_text() for page in PdfReader(BytesIO(current.content)).pages] == pages
            assert (await observe("partial", 9, 1))["narrative_payload"] is None
        else:
            report = await observe("partial", 9, 1)
            assert report["narrative_payload"] == {
                "sections": [
                    dict(key=c.topic.key, title=c.topic.title, body=f"  Synthetic {c.topic.key}.  ")
                    for c in accepted.plan.chapters
                    if c.topic.key != "desires"
                ]
            }
            assert report["missing_sections"] == [
                dict(
                    key="desires", title=next(c.topic.title for c in accepted.plan.chapters if c.topic.key == "desires")
                )
            ]


async def test_e29_09_08_legacy(client: httpx.AsyncClient, sessions: Sessions) -> None:
    uid, _, rid, _ = await legacy(sessions)
    client.cookies.set("access_token", create_access_token(str(uid))[0])
    async with sessions.begin() as db:
        await db.execute(
            update(m.NatalReport).values(
                assembled_payload={
                    "sections": [
                        {"body": "Legacy.", "hypotheses": ["secret"], "prompt": "secret", "raw_response": "secret"}
                    ]
                }
            )
        )
        await db.execute(
            update(m.NatalInfographicData).values(calculation_layer={"nested": [{"diagnostics": "secret"}]})
        )
    response = await client.get(f"{BASE}/{rid}")
    assert "Legacy." in response.text and "secret" not in response.text
    assert "secret" not in (await client.get(f"{BASE}/{rid}/infographic")).text


async def test_e29_09_08_failed_synthesis(client: httpx.AsyncClient, sessions: Sessions) -> None:
    eid, _ = await seed(sessions)
    await login(client, sessions, eid)
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).respond(200, json={"choices": []})
        await run_self_job(eid, Jobs(sessions), provider())
        progress = (await client.get(f"{BASE}/{eid}/progress")).json()
        assert progress["status"] == "narrative_failed" and progress["failed_segments"] is None
        assert progress["error_code"] == "narrative_unavailable" and not progress["can_retry"]
        assert route.call_count == 1


@pytest.mark.parametrize("reason", [None, "calls_exhausted", "publication_pending"])
async def test_e29_09_08_unpinned(client: httpx.AsyncClient, sessions: Sessions, reason: str | None) -> None:
    # Unverified at admission: no immutable publication authorization.
    eid, accepted = await seed(sessions)
    job = await login(client, sessions, eid)
    assert "publication" not in job.policy
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(
            side_effect=lambda req: reply(req, accepted, key_of(req), f"Synthetic {key_of(req)}.")
        )
        await run_self_job(eid, Jobs(sessions), provider())
        async with sessions.begin() as db:
            await db.execute(update(m.SelfJobV3).where(m.SelfJobV3.id == job.id).values(stop_reason=reason))
        progress = (await client.get(f"{BASE}/{eid}/progress")).json()
        assert progress["ready_segments"] == 10
        assert progress["status"] == "narrative_failed" and not progress["can_retry"]
        assert route.call_count == 11
