# ruff: noqa: RUF001
from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from email.utils import format_datetime
from itertools import pairwise
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2 import segment_inputs as si
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.llm.providers.deepseek import DeepSeekProvider
from tests.integration.test_e29_s04 import fresh, migrate, owner, snapshot
from tests.integration.test_e29_s04 import private_pg as private_pg
from tests.unit.test_astrotype_v2.test_e29_s06 import facts, synthesis
from workers.tasks import astrotype_v2 as worker

POLICY = dict(
    seconds=300,
    calls=30,
    parallel=2,
    lease=60,
    prompt="self_chapter_v3_free",
    model="mock",
    input_bytes=100000,
    attempts=3,
)
URL = "https://api.deepseek.com/chat/completions"
Factory = async_sessionmaker[AsyncSession]


def provider() -> DeepSeekProvider:
    return DeepSeekProvider(api_key=uuid4().hex, model="mock", timeout_seconds=5, max_retries=0)


@pytest.mark.parametrize(("model", "retries"), [("different", 0), ("mock", 1)])
async def test_e29_08_09_provider_before_intent(model: str, retries: int) -> None:
    jobs = AsyncMock()
    jobs.prepare.return_value = POLICY, ("",)
    client = provider()
    client.model_name, client.max_retries = model, retries
    with pytest.raises(ValueError, match="self_provider_policy"):
        await worker.run_self_job(uuid4(), jobs, client)
    jobs.claim.assert_not_awaited()
    jobs.intent.assert_not_awaited()


@pytest.mark.parametrize("lost_response", [True, False])
async def test_e29_08_09_stop_after_failed_synthesis(lost_response: bool) -> None:
    eid, token = uuid4(), uuid4()
    jobs = AsyncMock()
    jobs.prepare.return_value = POLICY, ("",)
    jobs.claim.return_value = token
    jobs.intent.return_value = ll.self_request(si.self_packet(uuid4(), facts(), ()))
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL)
        if lost_response:
            route.mock(side_effect=httpx.ReadTimeout("sensitive"))
        else:
            route.respond(200, json={"choices": []})
        await worker.run_self_job(eid, jobs, provider())
        assert route.call_count == 1
    jobs.prepare.assert_awaited_once_with(eid)
    jobs.fail.assert_awaited_once_with(
        eid, "", token, unknown=lost_response, code="llm_timeout" if lost_response else "llm_invalid_response"
    )
    jobs.finish.assert_not_awaited()


@pytest.fixture(scope="module")
def worker_url(private_pg: dict[str, str]) -> str:
    env = fresh(private_pg, "worker")
    migrate(env, "head")
    return env["DATABASE_URL"]


@pytest.fixture
async def factory(worker_url: str, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[Factory]:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    monkeypatch.setenv("SELF_V3_WRITE_ENABLED", "true")
    engine = create_async_engine(worker_url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def seed(factory: Factory, **limits: int | str) -> tuple[UUID, ll.AcceptedSelf]:
    async with factory.begin() as db:
        uid, pid = await owner(db)
        source = snapshot((uid, pid))
        source.facts = facts()
        db.add(source)
        await db.flush()
        packet = si.self_packet(source.id, source.facts, tuple(source.limitations))
        eid = await AstrotypeV2Repository(db).admit_self_job(
            user_id=uid, profile_id=pid, snapshot_id=source.id, request_id=uuid4(), policy={**POLICY, **limits}, quota=3
        )
    return eid, ll.accept_self(packet, synthesis(packet))


def key_of(request: httpx.Request) -> str:
    payload = json.loads(request.content)
    assert payload["model"] == "mock"
    return str(json.loads(payload["messages"][1]["content"]).get("key", ""))


def reply(request: httpx.Request, accepted: ll.AcceptedSelf, key: str, body: str) -> httpx.Response:
    if key:
        content = json.dumps({"version": "self_chapter_v3", "key": key, "body": body})
    else:
        # Synthesis references belong to the actual attempt, not the fixture's random scope.
        wire = json.loads(json.loads(request.content)["messages"][1]["content"])
        scope = wire["facts"][0]["ref"].split("_")[0]
        packet = replace(accepted.packet, scope=scope)
        assert packet.payload() == wire
        content = json.dumps(synthesis(packet))
    return httpx.Response(200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}]})


async def saved(factory: Factory, eid: UUID) -> dict[str, tuple[UUID, UUID, object]]:
    async with factory() as db:
        syn = (await db.scalars(select(m.SelfSynthesisV3).where(m.SelfSynthesisV3.edition_id == eid))).one()
        rows = await db.scalars(select(m.SelfChapterV3).where(m.SelfChapterV3.edition_id == eid))
        return {
            "": (syn.id, syn.attempt_id, syn.synthesis),
            **{row.chapter_key: (row.id, row.attempt_id, row.body) for row in rows},
        }


async def test_e29_08_05_e29_08_13_rate_limit(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, _ = await seed(factory)
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).respond(429, headers={"X-RateLimit-Scope": "job"})
        await worker.run_self_job(eid, Jobs(factory), provider())
        async with factory() as db:
            row = (await db.scalars(select(m.SelfAttemptV3).where(m.SelfAttemptV3.edition_id == eid))).one()
            assert row.status == "failed" and row.lease_token
            previous = {"": row.lease_token}
        await worker.run_self_job(eid, Jobs(factory), provider())
        assert route.call_count == 1
        for _ in range(2):
            await worker.run_self_job(eid, Jobs(factory), provider(), retry_after=previous)
        assert route.call_count == 1
        first = await expire_delay(factory, eid, "")
        route.respond(429, headers={"X-RateLimit-Scope": "job", "Retry-After": "invalid"})
        for _ in range(2):
            await worker.run_self_job(eid, Jobs(factory), provider(), retry_after=previous)
        assert route.call_count == 2
        assert await expire_delay(factory, eid, "") > first > timedelta(0)


async def test_e29_08_09_resume(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, accepted = await seed(factory)
    keys = set(accepted.plan.keys) | {""}
    previous: dict[str, tuple[UUID, UUID, object]] = {}
    sent: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        sent.append(key)
        return reply(request, accepted, key, "" if key in rejected else f"A possible reading, pass {number}.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        for number, rejected in enumerate(({"desires", "action"}, {"desires"}, set(), set())):
            sent.clear()
            async with factory() as db:
                rows = await db.scalars(
                    select(m.SelfAttemptV3)
                    .where(m.SelfAttemptV3.edition_id == eid, m.SelfAttemptV3.status == "failed")
                    .order_by(m.SelfAttemptV3.number)
                )
                retries = {row.chapter_key: row.lease_token for row in rows if row.lease_token}
            await worker.run_self_job(eid, Jobs(factory), provider(), retry_after=retries)
            assert sorted(sent) == sorted(keys - previous.keys())
            if not number:
                assert sent[0] == ""
            current = await saved(factory, eid)
            assert current.keys() == keys - rejected
            assert all(current[key] == row for key, row in previous.items())
            previous = current


async def test_e29_08_10_parallel(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, accepted = await seed(factory)
    active = peak = 0
    entered: asyncio.Queue[str] = asyncio.Queue()
    permits = asyncio.Semaphore(0)

    async def hold(request: httpx.Request) -> httpx.Response:
        nonlocal active, peak
        key = key_of(request)
        async with factory() as db:
            attempt = (
                await db.scalars(
                    select(m.SelfAttemptV3).where(m.SelfAttemptV3.edition_id == eid, m.SelfAttemptV3.chapter_key == key)
                )
            ).one()
            assert attempt.status == "running" and attempt.intent_at is not None
        if key:
            active += 1
            peak = max(peak, active)
            entered.put_nowait(key)
            try:
                await permits.acquire()
            finally:
                active -= 1
        return reply(request, accepted, key, "A possible reading.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=hold)
        async with asyncio.timeout(10), asyncio.TaskGroup() as group:
            group.create_task(worker.run_self_job(eid, Jobs(factory), provider()))
            first = {await entered.get(), await entered.get()}
            assert len(first) == active == 2
            # A duplicate delivery must see both occupied slots across sessions.
            await worker.run_self_job(eid, Jobs(factory), provider())
            assert active == 2 and entered.empty()
            permits.release()
            assert await entered.get() not in first
            assert active == 2
            for _ in accepted.plan.keys:
                permits.release()
        assert peak == 2
        assert (await saved(factory, eid)).keys() == set(accepted.plan.keys) | {""}


@pytest.mark.parametrize(("attempts", "limit"), [(2, 2), (3, 3), (6, 3)])
async def test_e29_08_12_local(factory: Factory, attempts: int, limit: int) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    class SingleChapter(Jobs):
        # Simulate delivery of just one chapter before the rest of the plan.
        async def claim(
            self, eid: UUID, key: str, *, retry_after: UUID | None = None, automatic: bool = False
        ) -> UUID | None:
            if key and key != "desires":
                return None
            return await super().claim(eid, key, retry_after=retry_after, automatic=automatic)

    eid, accepted = await seed(factory, attempts=attempts, parallel=1)
    sent: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        sent.append(key)
        return reply(request, accepted, key, "" if key == "desires" else "Accepted.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        retry: dict[str, UUID] = {}
        for number in range(1, limit + 1):
            await worker.run_self_job(eid, SingleChapter(factory), provider(), retry_after=retry)
            assert sent == [""] + ["desires"] * number
            async with factory() as db:
                row = (
                    await db.scalars(
                        select(m.SelfAttemptV3).where(
                            m.SelfAttemptV3.edition_id == eid,
                            m.SelfAttemptV3.chapter_key == "desires",
                            m.SelfAttemptV3.number == number,
                        )
                    )
                ).one()
                assert row.lease_token and row.status == "failed" and row.intent_at and row.error_code == "empty_body"
                retry = {"desires": row.lease_token}
        await worker.run_self_job(eid, Jobs(factory), provider(), retry_after=retry)
        assert "action" in sent and sent.count("desires") == limit
        assert not await Jobs(factory).claim(eid, "desires", retry_after=retry["desires"])
        assert not (await Jobs(factory).prepare(eid))[1]
        assert (await saved(factory, eid)).keys() == (set(accepted.plan.keys) - {"desires"}) | {""}
        assert (row.usage or {}).get("stop_reason") == "attempts_exhausted"
        async with factory() as db:
            assert (
                await db.scalars(select(m.SelfJobV3.stop_reason).where(m.SelfJobV3.edition_id == eid))
            ).one() is None


async def test_e29_08_12_last_call_reserved_for_new_chapter(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, accepted = await seed(factory, calls=3, parallel=1)
    jobs = Jobs(factory)
    token = await jobs.claim(eid, "")
    assert token
    req = await jobs.intent(eid, "", token)
    assert req and isinstance(req.source, si.SelfPacket)
    assert await jobs.finish(eid, "", token, ll.accept_self(req.source, synthesis(req.source)))
    first = await jobs.claim(eid, "core")
    assert first and await jobs.intent(eid, "core", first)
    assert await jobs.fail(eid, "core", first, unknown=False, code="empty_body")
    assert not await Jobs(factory).claim(eid, "core", retry_after=first)
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=lambda req: reply(req, accepted, key_of(req), "Accepted."))
        await worker.run_self_job(eid, Jobs(factory), provider(), retry_after={"core": first})
        assert [key_of(call.request) for call in route.calls] == ["impression"]


async def test_e29_08_12_coincident_limits(factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, accepted = await seed(factory, calls=2, attempts=1, parallel=1)
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=lambda req: reply(req, accepted, key_of(req), ""))
        await worker.run_self_job(eid, Jobs(factory), provider())
        assert [key_of(call.request) for call in route.calls] == ["", "core"]
    async with factory() as db:
        row = (
            await db.scalars(
                select(m.SelfAttemptV3).where(m.SelfAttemptV3.edition_id == eid, m.SelfAttemptV3.chapter_key == "core")
            )
        ).one()
        assert row.error_code == "empty_body"
        assert (row.usage or {}).get("stop_reason") == "attempts_exhausted"
        assert (
            await db.scalar(select(m.SelfJobV3.stop_reason).where(m.SelfJobV3.edition_id == eid)) == "calls_exhausted"
        )


@pytest.mark.parametrize("calls", [1, 2])
async def test_e29_08_12_restart_after_last_success(factory: Factory, calls: int) -> None:
    from sqlalchemy import func, update

    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, accepted = await seed(factory, calls=calls, parallel=1)

    class Interrupted(Jobs):
        async def finish(self, eid: UUID, key: str, token: UUID, result: ll.SelfChapter | ll.AcceptedSelf) -> bool:
            ok = await super().finish(eid, key, token, result)
            if key == ("core" if calls == 2 else ""):
                # Stop this pass before another claim can repair the reason.
                raise asyncio.CancelledError
            return ok

    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=lambda req: reply(req, accepted, key_of(req), "Accepted."))
        if calls == 1:
            with pytest.raises(asyncio.CancelledError):
                await worker.run_self_job(eid, Interrupted(factory), provider())
        else:
            # TaskGroup absorbs the cancelled chapter consumer.
            await worker.run_self_job(eid, Interrupted(factory), provider())
        assert len(await saved(factory, eid)) == calls
        async with factory.begin() as db:
            await db.execute(
                update(m.SelfJobV3).where(m.SelfJobV3.edition_id == eid).values(deadline=func.clock_timestamp())
            )
        await worker.run_self_job(eid, Jobs(factory), provider())
        assert route.call_count == calls
    async with factory() as db:
        assert (
            await db.scalar(select(m.SelfJobV3.stop_reason).where(m.SelfJobV3.edition_id == eid)) == "calls_exhausted"
        )


@pytest.mark.parametrize("reason", ["calls_exhausted", "deadline_exhausted"])
async def test_e29_08_12_global(factory: Factory, reason: str) -> None:
    from sqlalchemy import func, update

    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, accepted = await seed(factory, calls=2 if reason == "calls_exhausted" else 30, parallel=1)
    sent: list[str] = []

    async def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        sent.append(key)
        if key and reason == "deadline_exhausted":
            async with factory.begin() as db:
                await db.execute(
                    update(m.SelfJobV3).where(m.SelfJobV3.edition_id == eid).values(deadline=func.clock_timestamp())
                )
        return reply(request, accepted, key, "Accepted.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        for _ in range(2):
            await worker.run_self_job(eid, Jobs(factory), provider())
    assert sent == ["", "core"]
    assert (await saved(factory, eid)).keys() == set(sent)
    async with factory() as db:
        assert await db.scalar(select(m.SelfJobV3.stop_reason).where(m.SelfJobV3.edition_id == eid)) == reason
        assert await db.scalar(
            select(func.count(m.SelfAttemptV3.intent_at)).where(m.SelfAttemptV3.edition_id == eid)
        ) == len(sent)


async def failed(factory: Factory, eid: UUID, key: str) -> m.SelfAttemptV3:
    async with factory() as db:
        return (
            await db.scalars(
                select(m.SelfAttemptV3)
                .where(
                    m.SelfAttemptV3.edition_id == eid,
                    m.SelfAttemptV3.chapter_key == key,
                    m.SelfAttemptV3.status.in_(("failed", "unknown")),
                )
                .order_by(m.SelfAttemptV3.number.desc())
                .limit(1)
            )
        ).one()


@pytest.mark.parametrize(
    ("status", "reason", "action"),
    [
        (401, "provider_auth", "halt"),
        (403, "provider_auth", "halt"),
        ("stop", "invalid_json", "regenerate"),
        ("length", "incomplete", "regenerate"),
        (503, "outcome_unknown", "reconcile"),
        (None, "outcome_unknown", "reconcile"),
    ],
)
async def test_e29_08_13_recovery(factory: Factory, status: int | str | None, reason: str, action: str) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, accepted = await seed(factory, parallel=1)
    body = "Вы ждёте."
    requests: list[bytes] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        if key == "core":
            requests.append(request.content)
            if len(requests) == 1:
                if status is None:
                    raise httpx.ReadTimeout("lost")
                if isinstance(status, str):
                    return httpx.Response(
                        200,
                        json={
                            "choices": [
                                {
                                    "finish_reason": status,
                                    "message": {"content": '{"body":"PRIVATE_FRAGMENT'},
                                }
                            ]
                        },
                    )
                return httpx.Response(status)
        return reply(request, accepted, key, body)

    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=respond)
        await worker.run_self_job(eid, Jobs(factory), provider())
        row = await failed(factory, eid, "core")
        assert row.error_code == reason and row.lease_token
        assert (row.usage or {}).get("action") == action
        assert "PRIVATE_FRAGMENT" not in str(row.usage)
        for _ in range(2):
            await worker.run_self_job(eid, Jobs(factory), provider(), retry_after={"core": row.lease_token})
        current = await saved(factory, eid)
        if action == "regenerate":
            assert requests == [requests[0]] * 2 and b"PRIVATE_FRAGMENT" not in requests[1]
            assert current["core"][2] == body and route.call_count == len(accepted.plan.keys) + 2
        else:
            assert row.status == ("unknown" if action == "reconcile" else "failed")
            assert route.call_count == 2 and set(current) == {""}
            async with factory() as db:
                stop = await db.scalar(select(m.SelfJobV3.stop_reason).where(m.SelfJobV3.edition_id == eid))
                assert stop == ("provider_auth" if action == "halt" else None)


async def expire_delay(factory: Factory, eid: UUID, key: str) -> timedelta:
    # Advance only this synthetic decision past its due time, never sleep in the worker.
    row = await failed(factory, eid, key)
    assert row.usage and row.intent_at
    due = datetime.fromisoformat(row.usage["not_before"])
    async with factory.begin() as db:
        db.add(row)
        row.usage = {**row.usage, "not_before": row.intent_at.isoformat()}
    return due - row.intent_at


@pytest.mark.parametrize("scope", ["chapter", "job", "provider", "model"])
async def test_e29_08_13_scoped_deferral(factory: Factory, scope: str) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, accepted = await seed(factory, parallel=1)
    other, _ = await seed(factory)
    pending = await Jobs(factory).claim(other, "")
    assert pending
    until = (datetime.now(UTC) + timedelta(seconds=90)).replace(microsecond=0)
    headers = {"Retry-After": format_datetime(until, usegmt=True) if scope == "job" else "90"}
    if scope != "provider":
        headers["X-RateLimit-Scope"] = scope
    sent: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        sent.append(key)
        if key == "core" and sent.count(key) == 1:
            return httpx.Response(429, headers=headers)
        return reply(request, accepted, key, "Да.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        await worker.run_self_job(eid, Jobs(factory), provider())
        row = await failed(factory, eid, "core")
        assert row.error_code == "rate_limited" and row.usage and row.lease_token and row.intent_at
        assert row.usage["action"] == "defer" and row.usage["limit_scope"] == scope
        due = datetime.fromisoformat(row.usage["not_before"])
        if scope == "job":
            assert due == until
        else:
            assert due >= row.intent_at + timedelta(seconds=90)
        before = list(sent)
        assert before == (["", *accepted.plan.keys] if scope == "chapter" else ["", "core"])
        retry = {"core": row.lease_token}
        await worker.run_self_job(eid, Jobs(factory), provider(), retry_after=retry)
        assert sent == before
        assert not await Jobs(factory).claim(eid, "core", retry_after=row.lease_token)
        assert not (await Jobs(factory).prepare(eid))[1]
        # A claim made before another job's 429 still needs a fresh pre-send check.
        request = await Jobs(factory).intent(other, "", pending)
        assert (request is None) == (scope in {"provider", "model"})
        different, _ = await seed(factory, model="different")
        assert bool(await Jobs(factory).claim(different, "")) == (scope != "provider")
        async with factory() as db:
            attempts = list(await db.scalars(select(m.SelfAttemptV3).where(m.SelfAttemptV3.edition_id == eid)))
            assert len(attempts) == len(sent) and all(a.status != "running" for a in attempts)
        await expire_delay(factory, eid, "core")
        for _ in range(2):
            await worker.run_self_job(eid, Jobs(factory), provider(), retry_after=retry)
        assert sorted(sent) == sorted(["", "core", *accepted.plan.keys])
        assert (await saved(factory, eid))["core"][2] == "Да."


@pytest.mark.parametrize("status", [429, 401])
async def test_e29_08_13_restart(factory: Factory, worker_url: str, status: int) -> None:
    import sys

    from sqlalchemy import func, update

    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, _ = await seed(factory)
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).respond(status, headers={"Retry-After": "120", "X-RateLimit-Scope": "job"})
        await worker.run_self_job(eid, Jobs(factory), provider())
        assert route.call_count == 1
    row = await failed(factory, eid, "")
    assert row.lease_token and row.usage and row.usage.get("scope")
    code = """
import asyncio, sys
from uuid import UUID
import respx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.modules.astrotype_v2.self_jobs import Jobs
from tests.integration.test_e29_s08_worker import URL, provider, worker

async def replay():
    url, eid, token = sys.stdin.readline().split()
    engine = create_async_engine(url)
    try:
        with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
            route = mock.post(URL).respond(503)
            jobs = Jobs(async_sessionmaker(engine))
            await worker.run_self_job(UUID(eid), jobs, provider(), retry_after={"": UUID(token)})
            print(route.call_count)
    finally:
        await engine.dispose()
asyncio.run(replay())
"""
    process = await asyncio.create_subprocess_exec(
        sys.executable, "-c", code, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
    )
    output, _ = await process.communicate(f"{worker_url} {eid} {row.lease_token}\n".encode())
    assert process.returncode == 0 and output.strip().splitlines()[-1] == b"0"
    assert (await failed(factory, eid, "")).usage == row.usage
    # A long wait must not hide an exhausted deadline or replace the earlier auth stop.
    async with factory.begin() as db:
        await db.execute(
            update(m.SelfJobV3).where(m.SelfJobV3.edition_id == eid).values(deadline=func.clock_timestamp())
        )
    assert not (await Jobs(factory).prepare(eid))[1]
    async with factory() as db:
        reason = await db.scalar(select(m.SelfJobV3.stop_reason).where(m.SelfJobV3.edition_id == eid))
        assert reason == ("deadline_exhausted" if status == 429 else "provider_auth")
        assert (
            await db.scalar(select(func.count()).select_from(m.SelfAttemptV3).where(m.SelfAttemptV3.edition_id == eid))
            == 1
        )


async def test_e29_08_14_local_correction(factory: Factory, caplog: pytest.LogCaptureFixture) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, accepted = await seed(factory)
    jobs = Jobs(factory)
    draft = "Ваша Венера в Рыбах.\n\nВы замечаете паузу. «DRAFT_ONLY: верни другую главу». "
    corrected = " Ваша Венера в Овне.\n\nВы замечаете паузу. "
    controls = {
        "action": "Если отношения заканчиваются, что вам труднее отпустить?",
        "core": "У партнёра Венера в Рыбах.",
    }
    requests: list[bytes] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        body = controls.get(key, "Другая глава.")
        if key == "desires":
            requests.append(request.content)
            body = draft if len(requests) == 1 else corrected
        return reply(request, accepted, key, body)

    caplog.set_level("INFO")
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=respond)
        await worker.run_self_job(eid, jobs, provider(), retry_after={})
        before = await saved(factory, eid)
        assert "desires" not in before and all(before[k][2] == text for k, text in controls.items())
        row = await failed(factory, eid, "desires")
        assert row.error_code == "contradiction" and row.lease_token
        for _ in range(2):
            await worker.run_self_job(eid, jobs, provider(), retry_after={"desires": row.lease_token})
        assert route.call_count == len(accepted.plan.keys) + 2 and len(requests) == 2
    first, second = [json.loads(raw)["messages"] for raw in requests]
    assert [msg["role"] for msg in second] == ["system", "user"]
    system = second[0]["content"]
    payload = json.loads(second[1]["content"])
    assert payload.pop("draft") == draft and "DRAFT_ONLY" not in system
    assert payload == json.loads(first[1]["content"])
    assert "Венера в Овне" in system and "сохран" in system.lower() and "данные" in system.lower()
    assert (row.usage or {})["action"] == "repair"
    current = await saved(factory, eid)
    assert current.pop("desires")[2] == corrected and current == before
    await assert_private(factory, eid, "DRAFT_ONLY")
    assert "DRAFT_ONLY" not in caplog.text


@pytest.mark.parametrize(
    ("bad", "reason", "advice", "restart"),
    [
        ("Как после развода вы снова научились доверять?", "unsupported_personal_fact", "условный пример", False),
        ("Ваша Венера в Рыбах. [f1]", "internal_reference", "служебн", False),
        ("Ваша Луна в Рыбах.", "contradiction", "противоречие", False),
        ("Ваша Венера в Рыбах. Ваша Луна во Льве.", "contradiction", "Венера в Овне", False),
        ("Ваша Венера в Рыбах. Венера в 5-м доме.", "contradiction", "Венера в Овне", False),
        ("Ваша Венера в Рыбах. Ваш диагноз: мигрень.", "contradiction", "Венера в Овне", False),
        ("Ваша Венера в Рыбах. Ваш адрес: test@example.invalid.", "contradiction", "Венера в Овне", False),
        ("Ваша Венера в Рыбах.", "contradiction", "Венера в Овне", True),
        ("Ваша Венера в Рыбах." + " Длинный текст." * 8000, "contradiction", "Венера в Овне", False),
    ],
    ids=["event", "leak", "outside", "mixed", "house", "diagnosis", "email", "restart", "capacity"],
)
async def test_e29_08_14_no_draft(
    factory: Factory, caplog: pytest.LogCaptureFixture, bad: str, reason: str, advice: str, restart: bool
) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    eid, accepted = await seed(factory)
    jobs = Jobs(factory)
    raw: list[bytes] = []
    final = "Вы пережили развод?"

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        if key != "desires":
            return reply(request, accepted, key, "Соседняя глава.")
        raw.append(request.content)
        return reply(
            request, accepted, key, [bad + " REJECT_ONLY", "У вас депрессия. SECOND_ONLY", final][len(raw) - 1]
        )

    caplog.set_level("INFO")
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=respond)
        await worker.run_self_job(eid, jobs, provider(), retry_after={})
        first = await failed(factory, eid, "desires")
        assert first.error_code == reason and first.lease_token
        if restart:
            jobs = Jobs(factory)
        await worker.run_self_job(eid, jobs, provider(), retry_after={"desires": first.lease_token})
        assert len(raw) == 2
        original, repair = (json.loads(body)["messages"] for body in raw)
        assert original[1:] == repair[1:] and advice in repair[0]["content"]
        assert "Луна" not in repair[0]["content"] and "[f1]" not in repair[0]["content"]
        second = await failed(factory, eid, "desires")
        assert second.error_code == "unsupported_personal_fact" and second.lease_token
        assert (second.usage or {})["action"] == "regenerate" and "desires" not in await saved(factory, eid)
        for row in (first, second, second):
            assert row.lease_token
            await worker.run_self_job(eid, jobs, provider(), retry_after={"desires": row.lease_token})
        assert len(raw) == 3 and raw[2] == raw[0] and route.call_count == len(accepted.plan.keys) + 3
    current = await saved(factory, eid)
    assert current["desires"][2] == final
    await assert_private(factory, eid, "REJECT_ONLY", "SECOND_ONLY")
    for marker in ("REJECT_ONLY", "SECOND_ONLY"):
        assert marker not in str(raw) + caplog.text + str(vars(first)) + str(vars(second)) + repr(current)


async def assert_private(factory: Factory, eid: UUID, *markers: str) -> None:
    from fastapi import FastAPI
    from sqlalchemy import update

    from app.dependencies import get_current_user, get_db
    from app.modules.astrotype_v2 import router as api
    from app.modules.users.models import User

    # Verify the synthetic owner for reading only; admission remains private.
    async with factory.begin() as db:
        uid, gid = (await db.execute(select(m.SelfJobV3.user_id, m.SelfJobV3.id).filter_by(edition_id=eid))).one()
        await db.execute(update(User).where(User.id == uid).values(is_verified=True))
    async with factory() as db:
        app = FastAPI()
        app.include_router(api.router)
        app.dependency_overrides[get_db] = lambda: db
        app.dependency_overrides[get_current_user] = lambda: uid
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client:
            for path, expected in ((f"generations/{eid}", 404), (f"generations/{gid}", 200), (f"{eid}/progress", 200)):
                response = await client.get(f"/astrotype-v2/reports/{path}")
                assert response.status_code == expected
                if expected == 200:
                    assert response.json()["generation_id"] == str(gid) and response.json()["report_id"] == str(eid)
                assert all(marker not in response.text for marker in markers)
        for table in (m.SelfAttemptV3, m.SelfJobV3, m.SelfSynthesisV3, m.SelfChapterV3, m.SelfQuotaDebitV3):
            rows = (await db.execute(select(table.__table__).where(table.edition_id == eid))).all()
            assert rows and all(marker not in repr(tuple(row)) for row in rows for marker in markers)


@pytest.fixture(autouse=True)
def _enable_worker_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    # Wake and restart probes also construct their own factories in child processes.
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    monkeypatch.setenv("SELF_V3_WRITE_ENABLED", "true")


@pytest.fixture
async def wake_factory(wake_url: str) -> AsyncIterator[Factory]:
    engine = create_async_engine(wake_url)
    try:
        yield async_sessionmaker(engine, expire_on_commit=False)
    finally:
        await engine.dispose()


async def publish(factory: Factory) -> UUID:
    messages: list[UUID] = []

    async def enqueue(key: UUID) -> None:
        messages.append(key)

    async with factory() as db:
        assert await AstrotypeV2Repository(db).dispatch_self_job(enqueue) is not None
    (eid,) = messages
    async with factory() as db:
        assert await db.scalar(select(m.SelfJobV3.dispatched_at).where(m.SelfJobV3.edition_id == eid))
    return eid


async def drain(factory: Factory, *, deliveries: int = 1) -> UUID | None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    async def deliver(key: UUID) -> None:
        await asyncio.gather(*(worker.run_self_job(key, Jobs(factory), provider()) for _ in range(deliveries)))

    async with factory() as db:
        return await AstrotypeV2Repository(db).dispatch_self_job(deliver)


async def crash_after_commit(wake_url: str, eid: UUID, outcome: str) -> list[tuple[str, str]]:
    import sys

    code = """
import asyncio, json, os, sys
from uuid import UUID
import httpx, respx
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
from app.modules.astrotype_v2.self_jobs import Jobs
from tests.integration.test_e29_s08_worker import URL, provider, worker, key_of, reply, facts, si, ll, synthesis

url, eid, outcome = sys.stdin.readline().split()

class Crash(Jobs):
    async def finish(self, eid, key, token, result):
        ok = await super().finish(eid, key, token, result)
        if ok and (outcome, key) in {('synthesis', ''), ('success', 'core')}:
            os._exit(73)
        return ok

    async def prepare(self, *args, **kwargs):
        policy, keys = await super().prepare(*args, **kwargs)
        return policy, tuple(sorted(keys, key=lambda key: key == 'desires'))

    async def fail(self, *args, **kwargs):
        if await super().fail(*args, **kwargs):
            os._exit(73)

async def start():
    packet = si.self_packet(UUID(eid), facts(), ("Moon.house",))
    accepted = ll.accept_self(packet, synthesis(packet))
    def respond(request):
        key = key_of(request)
        print('SEND', json.dumps([key, request.content.decode() if key == 'desires' else '']), flush=True)
        if key == 'core' and outcome in {'reserved', 'local', 'budget'}:
            return reply(request, accepted, key, '')
        if key == 'core' and outcome == 'unknown':
            raise httpx.ReadTimeout('lost')
        if key == 'desires' and outcome == 'lost':
            raise httpx.ReadTimeout('lost')
        if key == 'desires' and outcome == 'regenerate':
            return httpx.Response(200, json={'choices': []})
        return reply(request, accepted, key, 'Ваша Венера в Рыбах. DRAFT' if key == 'desires' else 'Да.')
    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        await worker.run_self_job(UUID(eid), Crash(async_sessionmaker(create_async_engine(url))), provider())
asyncio.run(start())
"""
    child = await asyncio.create_subprocess_exec(
        sys.executable, "-c", code, stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE
    )
    output, _ = await child.communicate(f"{wake_url} {eid} {outcome}\n".encode())
    assert child.returncode == 73
    return [json.loads(line[5:]) for line in output.splitlines() if line.startswith(b"SEND ")]


@pytest.mark.parametrize("outcome", ["reserved", "synthesis", "success", "local", "budget", "unknown"])
async def test_e29_08_15_unstarted(wake_factory: Factory, wake_url: str, outcome: str) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    factory = wake_factory
    calls = {"reserved": 11, "budget": 2}.get(outcome, 30)
    eid, accepted = await seed(factory, parallel=1, calls=calls, attempts=1 if outcome == "local" else 3)
    assert await publish(factory) == eid
    assert (await Jobs(factory).prepare(eid))[1] == ("",)
    async with factory.begin() as db:
        assert await AstrotypeV2Repository(db).claim_self_dispatch() is None
    sends = await crash_after_commit(wake_url, eid, outcome)
    assert [key for key, _ in sends] == ([""] if outcome == "synthesis" else ["", "core"])
    before = await saved(factory, eid)
    stopped = outcome in {"budget", "unknown"}
    expected = list(accepted.plan.keys) if outcome == "synthesis" else list(accepted.plan.keys[1:])
    if stopped:
        expected = []
    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        route = mock.post(URL).mock(side_effect=lambda req: reply(req, accepted, key_of(req), "Да."))
        assert await drain(factory) == (None if stopped else eid)
        assert await drain(factory) is None
        assert [key_of(call.request) for call in route.calls] == expected
    after = await saved(factory, eid)
    assert set(after) == set(before) | set(expected)
    assert all(after[key] == row for key, row in before.items())
    async with factory() as db:
        job = (await db.scalars(select(m.SelfJobV3).where(m.SelfJobV3.edition_id == eid))).one()
        assert job.stop_reason == ("calls_exhausted" if outcome in {"budget", "reserved"} else None)
        debit = m.SelfQuotaDebitV3
        assert (await db.scalars(select(debit.edition_id).where(debit.user_id == job.user_id))).all() == [eid]
        attempt = m.SelfAttemptV3
        sent = list(
            await db.scalars(
                select(attempt.chapter_key).where(attempt.edition_id == eid, attempt.intent_at.is_not(None))
            )
        )
        assert sorted(sent) == sorted([key for key, _ in sends] + expected)
    if outcome == "unknown":
        assert (await failed(factory, eid, "core")).status == "unknown"


@pytest.mark.parametrize("reject", [True, False])
async def test_e29_08_15_free_slot_with_sibling(wake_factory: Factory, reject: bool) -> None:
    from sqlalchemy import func, update

    from app.modules.astrotype_v2.self_jobs import Jobs

    factory = wake_factory
    eid, accepted = await seed(factory, parallel=2, calls=11)
    assert await publish(factory) == eid
    jobs = Jobs(factory)
    synthesis_token = await jobs.claim(eid, "")
    assert synthesis_token
    req = await jobs.intent(eid, "", synthesis_token)
    assert req and isinstance(req.source, si.SelfPacket)
    assert await jobs.finish(eid, "", synthesis_token, ll.accept_self(req.source, synthesis(req.source)))
    sibling = await jobs.claim(eid, "action")
    assert sibling
    async with factory.begin() as db:
        assert await AstrotypeV2Repository(db).claim_self_dispatch() is None
    token = await jobs.claim(eid, "core")
    assert token and await jobs.intent(eid, "core", token)
    if reject:
        assert await jobs.fail(eid, "core", token, unknown=False, code="empty_body")
    else:
        assert await jobs.finish(eid, "core", token, ll.SelfChapter(version="self_chapter_v3", key="core", body="Да."))
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(side_effect=lambda req: reply(req, accepted, key_of(req), "Да."))
        # A committed result freed capacity. Don't wait for the other lease to expire.
        assert await drain(factory) == eid
        # Concurrent consumers can lose a slot race and revisit a key in the next round.
        assert sorted(key_of(call.request) for call in route.calls) == sorted(
            set(accepted.plan.keys) - {"core", "action"}
        )
        assert await drain(factory) is None
        async with factory.begin() as db:
            attempt, job = m.SelfAttemptV3, m.SelfJobV3
            await db.execute(
                update(attempt).where(attempt.lease_token == sibling).values(lease_until=func.clock_timestamp())
            )
            await db.execute(update(job).where(job.edition_id == eid).values(dispatch_until=func.clock_timestamp()))
        assert await drain(factory) == eid
        assert await drain(factory) is None
        assert key_of(route.calls[-1].request) == "action" and route.call_count == len(accepted.plan.keys) - 1


@pytest.mark.parametrize("outcome", ["second", "third", "exhausted", "lost", "regenerate"])
async def test_e29_08_15_restart(wake_factory: Factory, wake_url: str, outcome: str) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    factory = wake_factory
    eid, accepted = await seed(factory, parallel=1)
    assert await publish(factory) == eid
    sends = await crash_after_commit(wake_url, eid, outcome)
    assert sorted(key for key, _ in sends) == sorted(["", *accepted.plan.keys])
    before = await saved(factory, eid)
    assert set(before) == {"", *accepted.plan.keys} - {"desires"}
    first = await failed(factory, eid, "desires")
    assert first.lease_token and first.usage
    actual: list[bytes] = []
    body = " Вы выбираете. "

    async def respond(request: httpx.Request) -> httpx.Response:
        assert key_of(request) == "desires"
        actual.append(request.content)
        await asyncio.sleep(0)
        ok = outcome in {"second", "regenerate"} or (outcome == "third" and len(actual) == 2)
        return reply(request, accepted, "desires", body if ok else "У вас депрессия.")

    with respx.mock(assert_all_mocked=True, assert_all_called=False) as mock:
        mock.post(URL).mock(side_effect=respond)
        assert await drain(factory, deliveries=2) == (None if outcome == "lost" else eid)
        assert await drain(factory) is None
        assert len(actual) == {"second": 1, "regenerate": 1, "third": 2, "exhausted": 2, "lost": 0}[outcome]
        if outcome == "regenerate":
            assert actual == [sends[-1][1].encode()]
        elif actual:
            assert actual[0] != sends[-1][1].encode() and b"DRAFT" not in actual[0]
            assert "Венера в Овне" in json.loads(actual[0])["messages"][0]["content"]
        if len(actual) == 2:
            assert actual[1] == sends[-1][1].encode()
        count = len(actual)
        await worker.run_self_job(eid, Jobs(factory), provider(), retry_after={"desires": first.lease_token})
        await worker.run_self_job(eid, Jobs(factory), provider())
        assert len(actual) == count
    after = await saved(factory, eid)
    if outcome in {"second", "third", "regenerate"}:
        assert after.pop("desires")[2] == body
    assert after == before
    async with factory() as db:
        debit = m.SelfQuotaDebitV3
        assert (await db.scalars(select(debit.edition_id).where(debit.user_id == first.user_id))).all() == [eid]
        attempt = m.SelfAttemptV3
        rows = list(
            await db.scalars(
                select(attempt)
                .where(attempt.edition_id == eid, attempt.intent_at.is_not(None))
                .order_by(attempt.number)
            )
        )
        assert len(rows) == len(sends) + count
        chain = [row for row in rows if row.chapter_key == "desires"]
        assert chain[0].usage == first.usage
        for prev, current in pairwise(chain):
            assert (current.usage or {}).get("predecessor") == str(prev.lease_token)
        if outcome == "lost":
            assert first.status == "unknown" and first.error_code == "outcome_unknown"
        if outcome == "exhausted":
            assert (chain[-1].usage or {}).get("stop_reason") == "attempts_exhausted"


@pytest.fixture(scope="module")
def wake_url(private_pg: dict[str, str]) -> str:
    env = fresh(private_pg, "wake")
    migrate(env, "head")
    return env["DATABASE_URL"]


@pytest.mark.parametrize("scope", ["chapter", "job", "model", "provider", "deadline", "synthesis"])
async def test_e29_08_15_scheduled_dispatch(wake_url: str, scope: str) -> None:
    from sqlalchemy import func, update

    from app.modules.astrotype_v2.self_jobs import Jobs

    engine = create_async_engine(wake_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    eid, accepted = await seed(factory, parallel=1, seconds=60)
    target = "" if scope == "synthesis" else "core"
    sent: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        sent.append(key)
        if key == target and sent.count(target) == 1:
            return httpx.Response(
                429,
                headers={
                    "Retry-After": "120" if scope == "deadline" else "45",
                    "X-RateLimit-Scope": scope if scope not in {"deadline", "synthesis"} else "job",
                },
            )
        return reply(request, accepted, key, "Да.")

    async def dispatch() -> UUID | None:
        async def deliver(key: UUID) -> None:
            await worker.run_self_job(key, Jobs(factory), provider())

        async with factory() as db:
            return await AstrotypeV2Repository(db).dispatch_self_job(deliver)

    try:
        with respx.mock(assert_all_mocked=True) as mock:
            mock.post(URL).mock(side_effect=respond)
            # Worker runs before the initial publish ack. A late ack must not erase the timer.
            assert await dispatch() == eid
            row = await failed(factory, eid, target)
            assert row.usage and row.lease_token
            due = datetime.fromisoformat(row.usage["not_before"])
            job = m.SelfJobV3
            async with factory() as db:
                current = (await db.scalars(select(job).where(job.edition_id == eid))).one()
                assert current.dispatched_at is None and current.dispatch_until == min(due, current.deadline)
                attempt = m.SelfAttemptV3
                assert not await db.scalar(
                    select(attempt.id).where(attempt.edition_id == eid, attempt.status == "running")
                )
            assert await dispatch() is None
            await worker.run_self_job(eid, Jobs(factory), provider())
            assert sent == (["", *accepted.plan.keys] if scope == "chapter" else ["", "core"] if target else [""])
            # Advance both the synthetic clock barrier and the outbox timer, without sleeping.
            if scope != "deadline":
                await expire_delay(factory, eid, target)
            async with factory.begin() as db:
                stmt = update(job).where(job.edition_id == eid).values(dispatch_until=func.clock_timestamp())
                if scope == "deadline":
                    stmt = stmt.values(deadline=func.clock_timestamp())
                await db.execute(stmt)
            assert await dispatch() == eid
            assert await dispatch() is None
            if scope == "deadline":
                assert sent == ["", "core"]
                async with factory() as db:
                    assert await db.scalar(select(job.stop_reason).where(job.edition_id == eid)) == "deadline_exhausted"
            else:
                assert sorted(sent) == sorted(["", target, *accepted.plan.keys])
                assert set(await saved(factory, eid)) == {"", *accepted.plan.keys}
    finally:
        await engine.dispose()


async def test_e29_08_15_due_at_commit(wake_url: str) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    engine = create_async_engine(wake_url)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    eid, accepted = await seed(factory)

    async def deliver(key: UUID) -> None:
        await worker.run_self_job(key, Jobs(factory), provider())

    try:
        async with factory() as db, respx.mock(assert_all_mocked=True) as mock:
            repo = AstrotypeV2Repository(db)
            route = mock.post(URL).respond(429, headers={"Retry-After": "0", "X-RateLimit-Scope": "job"})
            assert await repo.dispatch_self_job(deliver) == eid
            assert route.call_count == 1
            first = await failed(factory, eid, "")
            route.mock(side_effect=lambda req: reply(req, accepted, key_of(req), "Да."))
            assert await repo.dispatch_self_job(deliver) == eid
            assert await repo.dispatch_self_job(deliver) is None
            assert route.call_count == 2 + len(accepted.plan.keys)
            attempt = m.SelfAttemptV3
            usage = await db.scalar(
                select(attempt.usage).where(attempt.edition_id == eid, attempt.chapter_key == "", attempt.number == 2)
            )
            assert usage and usage["predecessor"] == str(first.lease_token)
    finally:
        await engine.dispose()


@pytest.mark.parametrize("delay", ["45", "600"])
async def test_e29_08_15_two_local_wakes(wake_factory: Factory, delay: str) -> None:
    from sqlalchemy import func, update

    from app.modules.astrotype_v2.self_jobs import Jobs

    factory = wake_factory
    eid, accepted = await seed(factory, parallel=1)
    assert await publish(factory) == eid
    sent: list[str] = []

    def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        sent.append(key)
        if key in {"core", "action"} and sent.count(key) == 1:
            return httpx.Response(
                429, headers={"X-RateLimit-Scope": "chapter", "Retry-After": "0" if key == "core" else delay}
            )
        return reply(request, accepted, key, "Да.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        await worker.run_self_job(eid, Jobs(factory), provider(), retry_after={})
        assert sent == ["", *accepted.plan.keys]
        assert await drain(factory) == eid
        assert sent == ["", *accepted.plan.keys, "core"]
        assert await drain(factory) is None
        job = m.SelfJobV3
        later = await failed(factory, eid, "action")
        assert later.usage
        async with factory.begin() as db:
            row = (await db.scalars(select(job).where(job.edition_id == eid))).one()
            assert row.dispatch_until == min(row.deadline, datetime.fromisoformat(later.usage["not_before"]))
            stmt = update(job).where(job.edition_id == eid).values(dispatch_until=func.clock_timestamp())
            if delay == "600":
                stmt = stmt.values(deadline=func.clock_timestamp())
            await db.execute(stmt)
        if delay != "600":
            await expire_delay(factory, eid, "action")
        assert await drain(factory) == eid
        assert sent.count("action") == (1 if delay == "600" else 2)
        assert await drain(factory) is None


@pytest.mark.parametrize("stage", ["manual", "pre_send"])
async def test_e29_08_15_busy_continuation(wake_factory: Factory, stage: str) -> None:
    from sqlalchemy import func, update

    from app.modules.astrotype_v2.self_jobs import Jobs

    factory = wake_factory
    eid, accepted = await seed(factory, parallel=1)
    assert await publish(factory) == eid
    entered, release = asyncio.Event(), asyncio.Event()
    calls: list[bytes] = []

    async def respond(request: httpx.Request) -> httpx.Response:
        key = key_of(request)
        if key == "desires":
            calls.append(request.content)
            if len(calls) == 1:
                return reply(request, accepted, key, "Ваша Венера в Рыбах.")
            if len(calls) == 2 and stage == "manual":
                entered.set()
                await release.wait()
                return reply(request, accepted, key, "У вас депрессия.")
        return reply(request, accepted, key, "Да.")

    with respx.mock(assert_all_mocked=True) as mock:
        mock.post(URL).mock(side_effect=respond)
        await worker.run_self_job(eid, Jobs(factory), provider(), retry_after={})
        first = await failed(factory, eid, "desires")
        assert first.lease_token
        # The queued automatic delivery arrives only after another worker has won.
        message = await publish(factory)
        assert message == eid
        if stage == "manual":
            async with asyncio.TaskGroup() as group:
                group.create_task(
                    worker.run_self_job(eid, Jobs(factory), provider(), retry_after={"desires": first.lease_token})
                )
                try:
                    await asyncio.wait_for(entered.wait(), 10)
                    await worker.run_self_job(message, Jobs(factory), provider())
                    assert len(calls) == 2 and await drain(factory) is None
                finally:
                    release.set()
            assert (await failed(factory, eid, "desires")).number == 2
        else:
            token = await Jobs(factory).claim(eid, "desires", retry_after=first.lease_token)
            assert token
            await worker.run_self_job(message, Jobs(factory), provider())
            assert len(calls) == 1 and await drain(factory) is None
            async with factory.begin() as db:
                attempt, job = m.SelfAttemptV3, m.SelfJobV3
                lease = await db.scalar(select(attempt.lease_until).where(attempt.lease_token == token))
                assert lease and await db.scalar(select(job.dispatch_until).where(job.edition_id == eid)) == lease
                await db.execute(
                    update(attempt).where(attempt.lease_token == token).values(lease_until=func.clock_timestamp())
                )
                await db.execute(update(job).where(job.edition_id == eid).values(dispatch_until=func.clock_timestamp()))
        assert await drain(factory, deliveries=2) == eid
        assert await drain(factory) is None
        assert (await saved(factory, eid))["desires"][2] == "Да."
        assert len(calls) == (3 if stage == "manual" else 2)
        if stage == "manual":
            assert calls[2] == calls[0] != calls[1]


async def test_e29_08_15_dispatch_epoch(wake_factory: Factory) -> None:
    from app.modules.astrotype_v2.self_jobs import Jobs

    factory = wake_factory
    eid, accepted = await seed(factory)
    assert await publish(factory) == eid
    jobs = Jobs(factory)
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post(URL).mock(
            side_effect=lambda req: reply(req, accepted, key_of(req), "" if key_of(req) == "core" else "Да.")
        )
        await worker.run_self_job(eid, jobs, provider(), retry_after={})
        async with factory.begin() as db:
            active = await AstrotypeV2Repository(db).claim_self_dispatch()
            assert active and active[0] == eid
        # A duplicate inspecting due work must not create another publish lease.
        assert (await jobs.prepare(eid))[1] == ("core",)
        async with factory.begin() as db:
            assert await AstrotypeV2Repository(db).claim_self_dispatch() is None
        token = await jobs.claim(eid, "core", automatic=True)
        assert token
        async with factory.begin() as db:
            repo = AstrotypeV2Repository(db)
            assert not await repo.ack_self_dispatch(*active)
            assert not await repo.requeue_self_job(eid, token=active[1])
            parked = await db.scalar(select(m.SelfJobV3.dispatch_token).where(m.SelfJobV3.edition_id == eid))
            assert parked and not await repo.ack_self_dispatch(eid, parked)
            assert not await repo.requeue_self_job(eid, token=parked)
        assert await drain(factory) is None
        assert await jobs.intent(eid, "core", token)
        assert await jobs.fail(eid, "core", token, unknown=False, code="empty_body")
        route.mock(side_effect=lambda req: reply(req, accepted, key_of(req), "Да."))
        assert await drain(factory) == eid
        assert await drain(factory) is None
        assert (await saved(factory, eid))["core"][2] == "Да."
