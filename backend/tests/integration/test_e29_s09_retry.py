"""Retry authorization, durable replay and redelivery through the production router."""

import asyncio
from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from sqlalchemy import func, select, update

from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.astrotype_v2.self_jobs import Jobs
from app.modules.profiles.models import PersonProfile
from app.modules.users.models import User
from tests.integration.test_e29_s04 import snapshot
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s08_worker import POLICY, URL, key_of, provider, reply, saved
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_progress import BASE, login
from tests.integration.test_e29_s09_switch import admit, setup
from workers.tasks.self_jobs import run_self_job


@pytest.mark.parametrize(
    "case",
    [
        "resume",
        "profile",
        "revision",
        "deadline",
        "budget",
        "unknown",
        "exhausted",
        "revoked",
        "after_post",
        "after_revoke",
        "pending",
        "dispatch",
    ],
)
async def test_e29_09_09_retry(client: httpx.AsyncClient, sessions: Sessions, case: str) -> None:
    source, _, accepted = await setup(sessions)
    eid = await admit(sessions, source, uuid4(), calls=12 if case == "budget" else 30)
    job = await login(client, sessions, eid)
    path = f"{BASE}/{eid}"
    body = {"scope": "failed_only", "generation_id": str(job.id)}
    headers = {"Idempotency-Key": str(uuid4())}
    sent: list[str] = []

    async def retry() -> httpx.Response:
        return await client.post(path + "/regenerate", json=body, headers=headers)

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        sent.append(key)
        if key == "desires":
            if sent.count(key) == 1 or case == "exhausted":
                return reply(request, accepted, key, "")
            if sent.count(key) == 2:
                if case == "unknown":
                    raise httpx.ReadTimeout("private")
                return httpx.Response(403, json={"error": "private"})
        return reply(request, accepted, key, f"Synthetic {key}.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        await run_self_job(eid, Jobs(sessions), provider(), retry_after={})
        assert (await retry()).status_code == 409
        assert sent.count("desires") == 1
        conflict, _ = await asyncio.gather(retry(), run_self_job(eid, Jobs(sessions), provider()))
        assert conflict.status_code == 409
        assert sent.count("desires") == (3 if case == "exhausted" else 2)
        progress = (await client.get(path + "/progress")).json()
        assert progress["status"] == "partial" and not progress["can_retry"]
        assert (await retry()).status_code == 409
        if case in {"unknown", "exhausted"}:
            return
        async with sessions.begin() as db:
            # Operator clearance, never accepted as a client flag.
            await db.execute(
                update(m.SelfJobV3).where(m.SelfJobV3.stop_reason == "provider_auth").values(stop_reason=None)
            )
        if case == "budget":
            assert (await retry()).status_code == 409
            return
        assert (await client.get(path + "/progress")).json()["can_retry"] is True
        before = await saved(sessions, eid)
        async with sessions.begin() as db:
            if case == "profile":
                await db.execute(update(PersonProfile).values(latitude=30))
            if case == "revision":
                db.add(snapshot((job.user_id, job.profile_id)))
            if case == "deadline":
                await db.execute(update(m.SelfJobV3).values(deadline=datetime.now(UTC) - timedelta(seconds=5)))
            if case == "revoked":
                await db.execute(update(User).values(is_verified=False))
            if case == "pending":
                db.add(
                    m.SelfAttemptV3(
                        user_id=job.user_id,
                        profile_id=job.profile_id,
                        edition_id=eid,
                        chapter_key="desires",
                        stage="chapter",
                        number=3,
                        status="pending",
                    )
                )
            if case == "dispatch":
                await db.execute(
                    update(m.SelfJobV3).values(
                        dispatch_token=uuid4(),
                        dispatch_until=datetime.now(UTC) + timedelta(seconds=30),
                        dispatched_at=None,
                    )
                )
        if case not in {"resume", "after_post", "after_revoke"}:
            assert (await retry()).status_code == (403 if case == "revoked" else 409)
            if case != "revoked":
                assert not (await client.get(path + "/progress")).json()["can_retry"]
            assert await saved(sessions, eid) == before
            return
        other = await admit(sessions, source, uuid4())
        sibling = await login(client, sessions, other)
        wrong = {**body, "generation_id": str(sibling.id)}
        assert (await client.post(path + "/regenerate", json=wrong, headers=headers)).status_code == 409
        assert (await client.post(path + "/regenerate", json=body)).status_code == 409
        for key in ("body", "model", "key", "force"):
            bad = await client.post(path + "/regenerate", json={**body, key: "private"}, headers=headers)
            assert bad.status_code in {409, 422} and "private" not in bad.text
        a, b = await asyncio.wait_for(asyncio.gather(retry(), retry()), timeout=10)
        assert a.status_code == b.status_code == 202 and a.json() == b.json()
        receipt = a.json()
        assert UUID(receipt["retry_id"])
        assert receipt == dict(
            retry_id=receipt["retry_id"],
            generation_id=str(job.id),
            report_id=str(eid),
            narrative_version="self_v3",
            status="queued",
        )
        assert (await client.post(f"{BASE}/{other}/regenerate", json=wrong, headers=headers)).status_code == 409
        assert (
            await client.post(path + "/regenerate", json=body, headers={"Idempotency-Key": str(uuid4())})
        ).status_code == 409
        assert not (await client.get(path + "/progress")).json()["can_retry"]
        assert sent.count("desires") == 2
        if case == "after_post":
            async with sessions.begin() as db:
                await db.execute(update(PersonProfile).values(latitude=31))
        if case == "after_revoke":
            async with sessions.begin() as db:
                await db.execute(update(User).values(is_verified=False))
        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(m.SelfQuotaDebitV3)) == 2
            outbox = await db.get(m.SelfJobV3, job.id)
            assert outbox and outbox.dispatched_at is None and outbox.dispatch_token is None
            assert outbox.policy == job.policy and outbox.deadline == job.deadline
        delivered: list[UUID] = []

        async def send(target: UUID) -> None:
            delivered.append(target)

        async with sessions() as db:
            repo = AstrotypeV2Repository(db)
            while await repo.dispatch_self_job(send):
                assert len(delivered) <= 2
        assert delivered.count(eid) == 1
        start = len(sent)
        await asyncio.gather(*(run_self_job(eid, Jobs(sessions), provider()) for _ in range(2)))
        if case in {"after_post", "after_revoke"}:
            assert not sent[start:]
            return
        assert sent[start:] == ["desires"]
        after = await saved(sessions, eid)
        assert after.pop("desires") and after == before
        assert (await retry()).json() == receipt
        assert (await client.get(path + "/progress")).json()["status"] == "complete"
        async with sessions() as db:
            assert (
                await AstrotypeV2Repository(db).get_self_publication(user_id=job.user_id, profile_id=job.profile_id)
                == eid
            )
            assert await db.scalar(select(func.count()).select_from(m.SelfQuotaDebitV3)) == 2


@pytest.mark.parametrize(("calls", "attempts", "completed"), [(12, 3, True), (11, 3, False), (12, 1, False)])
async def test_e29_09_09_early_halt(
    client: httpx.AsyncClient, sessions: Sessions, calls: int, attempts: int, completed: bool
) -> None:
    source, _, accepted = await setup(sessions)
    async with sessions.begin() as db:
        eid = await AstrotypeV2Repository(db).admit_self_job(
            user_id=source.user_id,
            profile_id=source.profile_id,
            snapshot_id=source.id,
            request_id=uuid4(),
            policy={**POLICY, "calls": calls, "attempts": attempts},
            quota=1,
        )
    job = await login(client, sessions, eid)
    path = f"{BASE}/{eid}"
    sent: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        sent.append(key)
        if key == "core" and sent.count(key) == 1:
            return httpx.Response(403)
        return reply(request, accepted, key, f"Synthetic {key}.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        await run_self_job(eid, Jobs(sessions), provider())
        assert "core" in sent and "action" not in sent
        before = list(sent)
        async with sessions.begin() as db:
            await db.execute(
                update(m.SelfJobV3).where(m.SelfJobV3.stop_reason == "provider_auth").values(stop_reason=None)
            )
        progress = (await client.get(path + "/progress")).json()
        assert progress["can_retry"] and progress["status"] in {"partial", "narrative_failed"}
        await run_self_job(eid, Jobs(sessions), provider())
        assert sent == before
        response = await client.post(
            path + "/regenerate",
            json={"scope": "failed_only", "generation_id": str(job.id)},
            headers={"Idempotency-Key": str(uuid4())},
        )
        assert response.status_code == 202
        await run_self_job(eid, Jobs(sessions), provider())
        assert sent.count("") == 1 and sent.count("core") == (2 if completed else 1)
        assert all(sent.count(k) == 1 for k in accepted.plan.keys if k != "core")
        progress = (await client.get(path + "/progress")).json()
        assert progress["status"] == ("complete" if completed else "partial")
        assert not progress["can_retry"]
        async with sessions() as db:
            assert await db.scalar(select(func.count()).select_from(m.SelfQuotaDebitV3)) == 1
