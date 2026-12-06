"""Ordinary Child POST acceptance with real PostgreSQL and an offline dispatcher."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Coroutine
from datetime import UTC, datetime, timedelta
from typing import Any
from uuid import UUID, uuid4

import pytest
from httpx import AsyncClient, ReadError, Response
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.dependencies import get_current_user, get_db
from app.main import app
from app.modules.analytics.models import BusinessEvent
from app.modules.astrotype_v2.models import NatalChart
from app.modules.child import models
from app.modules.child.narrative import DisabledChildSegmentProvider
from app.modules.child.repository import ChildGenerationCreateResult, ChildRepository
from app.modules.child.service import accept_narrative_retry_generation, run_claimed_full_generation
from tests.integration.test_child_generation_lifecycle import (
    CountingProvider,
    LifecycleSeed,
    _grant_direct_child_access,
    _seed_claimable_full_pipeline,
    _seed_lifecycle,
)

pytestmark = pytest.mark.usefixtures("_setup_database")
REPORTS = "/api/v1/child/reports"


def _payload(seed: LifecycleSeed) -> dict[str, str]:
    return {"child_profile_id": str(seed.child_id), "questionnaire_session_id": str(seed.questionnaire_id)}


def _configure_http(monkeypatch: pytest.MonkeyPatch, owner_id: UUID) -> list[UUID]:
    app.dependency_overrides[get_current_user] = lambda: owner_id
    monkeypatch.setattr(settings, "CHILD_REPORT_ENABLED", True)
    monkeypatch.setattr(settings, "BUSINESS_MONITORING_ENABLED", True)
    dispatches: list[UUID] = []

    def dispatch(*, generation_id: UUID) -> str:
        dispatches.append(generation_id)
        return f"child-generation-{generation_id}"

    monkeypatch.setattr("app.modules.child.router.dispatch_child_generation", dispatch)
    return dispatches


def _independent_requests(db_session: AsyncSession) -> asyncio.Queue[int]:
    sessions = async_sessionmaker(db_session.bind, expire_on_commit=False)
    pids: asyncio.Queue[int] = asyncio.Queue()

    async def request_db() -> AsyncIterator[AsyncSession]:
        async with sessions() as db:
            await db.execute(text("SET LOCAL lock_timeout = '8s'"))
            pid = await db.scalar(text("SELECT pg_backend_pid()"))
            assert isinstance(pid, int)
            pids.put_nowait(pid)
            yield db

    app.dependency_overrides[get_db] = request_db
    return pids


async def _race_requests(
    *,
    db_session: AsyncSession,
    pids: asyncio.Queue[int],
    inserted: asyncio.Event,
    release: asyncio.Event,
    first_request: Callable[[], Coroutine[Any, Any, Response]],
    second_request: Callable[[], Coroutine[Any, Any, Response]],
    expected_lock_key: str | None = None,
) -> tuple[Response, Response]:
    tasks = [asyncio.create_task(first_request())]
    try:
        await asyncio.wait_for(inserted.wait(), 5)
        holder = await asyncio.wait_for(pids.get(), 3)
        tasks.append(asyncio.create_task(second_request()))
        waiter = await asyncio.wait_for(pids.get(), 3)

        async def observed_wait() -> None:
            while not await db_session.scalar(  # noqa: ASYNC110 - poll PostgreSQL's external lock state
                text(
                    "SELECT :holder = ANY(pg_blocking_pids(:waiter)) AND EXISTS ("
                    "SELECT FROM pg_locks WHERE pid = :waiter AND locktype = 'advisory' AND NOT granted "
                    "AND (CAST(:key AS text) IS NULL OR (objsubid = 1 AND "
                    "((CAST(classid AS bigint) << 32) | CAST(objid AS bigint)) = hashtextextended(:key, 0))))"
                ),
                {"holder": holder, "waiter": waiter, "key": expected_lock_key},
            ):
                await asyncio.sleep(0.01)

        await asyncio.wait_for(observed_wait(), 3)
        release.set()
        first, second = await asyncio.wait_for(asyncio.gather(*tasks), 8)
        return first, second
    finally:
        release.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await db_session.rollback()


@pytest.mark.parametrize("mode", ["archive", "purge"])
@pytest.mark.parametrize("delete_first", [False, True])
async def test_delete_and_ordinary_acceptance_share_lineage_fence(
    db_session: AsyncSession,
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    mode: str,
    delete_first: bool,
) -> None:
    seed = await _seed_lifecycle(db_session)
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)
    pids = _independent_requests(db_session)
    entered, release = asyncio.Event(), asyncio.Event()
    method = (
        ("archive_child" if mode == "archive" else "purge_child_domain")
        if delete_first
        else ("create_generation_idempotently")
    )
    original = getattr(ChildRepository, method)

    async def pause(self: ChildRepository, **kwargs: object) -> object:
        result = await original(self, **kwargs)
        entered.set()
        await asyncio.wait_for(release.wait(), 8)
        return result

    monkeypatch.setattr(ChildRepository, method, pause)

    async def post() -> Response:
        return await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": "race"})

    async def remove() -> Response:
        return await client.delete(f"/api/v1/child/children/{seed.child_id}", params={"mode": mode})

    first, second = await _race_requests(
        db_session=db_session,
        pids=pids,
        inserted=entered,
        release=release,
        first_request=remove if delete_first else post,
        second_request=post if delete_first else remove,
    )
    deleted, accepted = (first, second) if delete_first else (second, first)
    assert deleted.status_code == 204, deleted.text
    generations = (await db_session.scalars(select(models.ChildGeneration.generation_id))).all()
    if delete_first:
        assert accepted.status_code == 404, accepted.text
        assert accepted.json() == {"detail": "Child resource not found"}
        assert generations == dispatches == []
    else:
        assert accepted.status_code == 202, accepted.text
        accepted_id = UUID(accepted.json()["generation_id"])
        assert generations == ([accepted_id] if mode == "archive" else [])
        # Purge can overtake broker dispatch after the already committed acceptance.
        assert dispatches in ([], [accepted_id])


async def test_concurrent_different_keys_commit_one_generation_and_lost_response_replays_it(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed_lifecycle(db_session)
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)
    sessions = async_sessionmaker(db_session.bind, expire_on_commit=False)
    pids: asyncio.Queue[int] = asyncio.Queue()

    async def request_db() -> AsyncIterator[AsyncSession]:
        async with sessions() as db:
            await db.execute(text("SET LOCAL lock_timeout = '8s'"))
            pid = await db.scalar(text("SELECT pg_backend_pid()"))
            assert isinstance(pid, int)
            pids.put_nowait(pid)
            yield db

    app.dependency_overrides[get_db] = request_db
    inserted = asyncio.Event()
    allow_commit = asyncio.Event()
    create = ChildRepository.create_generation_idempotently

    async def pause_before_commit(self: ChildRepository, **kwargs: object) -> ChildGenerationCreateResult:
        result = await create(self, **kwargs)  # type: ignore[arg-type]
        if kwargs["idempotency_key"] == "original":
            assert result.created
            inserted.set()
            await asyncio.wait_for(allow_commit.wait(), 8)
        return result

    monkeypatch.setattr(ChildRepository, "create_generation_idempotently", pause_before_commit)

    async def post(key: str) -> Response:
        return await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": key})

    async def observed_advisory_wait(observer: AsyncSession, holder_pid: int, waiter_pid: int) -> None:
        while not await observer.scalar(  # noqa: ASYNC110 - poll PostgreSQL's external lock state
            text(
                "SELECT :holder = ANY(pg_blocking_pids(:waiter)) AND EXISTS ("
                "SELECT FROM pg_locks WHERE pid = :waiter AND locktype = 'advisory' AND NOT granted)"
            ),
            {"holder": holder_pid, "waiter": waiter_pid},
        ):
            await asyncio.sleep(0.01)

    first = asyncio.create_task(post("original"))
    tasks = [first]
    try:
        await asyncio.wait_for(inserted.wait(), 8)
        first_pid = await asyncio.wait_for(pids.get(), 3)
        second = asyncio.create_task(post("concurrent"))
        tasks.append(second)
        second_pid = await asyncio.wait_for(pids.get(), 3)
        async with sessions() as observer:
            await asyncio.wait_for(observed_advisory_wait(observer, first_pid, second_pid), 3)
            assert not (await observer.scalars(select(models.ChildGeneration))).all()
            assert dispatches == []
        allow_commit.set()
        original, concurrent = await asyncio.wait_for(asyncio.gather(*tasks), 8)
    finally:
        allow_commit.set()
        for task in tasks:
            if not task.done():
                task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)

    assert original.status_code == concurrent.status_code == 202, (original.text, concurrent.text)
    assert concurrent.json() == original.json()

    # Lose a successful response at the client transport boundary, after server commit.
    async def lose_response(response: Response) -> None:
        if response.request.headers.get("Idempotency-Key") == "lost":
            assert response.status_code == 202
            raise ReadError("test lost response", request=response.request)

    client.event_hooks["response"].append(lose_response)
    with pytest.raises(ReadError, match="test lost response"):
        await post("lost")
    # The reload has neither the response nor its key.
    after_loss = await post("reload")
    assert after_loss.status_code == 202, after_loss.text
    assert after_loss.json() == original.json()
    generation_id = UUID(after_loss.json()["generation_id"])
    assert dispatches == [generation_id]
    async with sessions() as observer:
        assert (await observer.scalars(select(models.ChildGeneration.generation_id))).all() == [generation_id]
        assert (
            await observer.scalars(
                select(models.ChildGenerationEvent.generation_id).where(
                    models.ChildGenerationEvent.event_code == "accepted"
                )
            )
        ).all() == [generation_id]
        assert (
            await observer.scalars(
                select(BusinessEvent.entity_id).where(BusinessEvent.event_type == "report_requested")
            )
        ).all() == [generation_id]


async def test_ready_generation_reuses_ordinary_post_but_not_explicit_regeneration(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    now = datetime.now(UTC)
    seed, generation = await _seed_claimable_full_pipeline(db_session, idempotency_key="original", snapshot_as_of=now)
    repo = ChildRepository(db_session)
    claim = await repo.claim_generation(
        generation_id=generation.generation_id, task_id="offline", now=now, lease_duration=timedelta(minutes=5)
    )
    assert claim is not None
    await db_session.commit()
    provider = CountingProvider()
    ready = await run_claimed_full_generation(db_session, claim=claim, provider=provider, now=now)
    assert ready.report_id is not None and ready.status == "ready"
    assert provider.calls > 0
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)

    replay = await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": "reload"})
    assert replay.status_code == 202, replay.text
    assert replay.json()["generation_id"] == str(ready.generation_id)
    assert replay.json()["report_id"] == str(ready.report_id)
    assert dispatches == []

    path = f"{REPORTS}/{ready.report_id}/regenerate"
    conflict = await client.post(path, json={"scope": "full_pair"}, headers={"Idempotency-Key": "reload"})
    assert conflict.status_code == 409, conflict.text
    await db_session.rollback()  # The shared HTTP test session does not close on 4xx.
    regenerated = await client.post(path, json={"scope": "full_pair"}, headers={"Idempotency-Key": "explicit"})
    assert regenerated.status_code == 202, regenerated.text
    successor = UUID(regenerated.json()["generation_id"])
    assert successor != ready.generation_id
    assert regenerated.json()["source_report_id"] == str(ready.report_id)
    assert dispatches == [successor]
    replay = await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": "another-reload"})
    assert replay.json()["generation_id"] == str(ready.generation_id)
    assert dispatches == [successor]


@pytest.mark.parametrize("scope", ["full_pair", "narrative_all"])
@pytest.mark.parametrize("regeneration_first", [False, True])
async def test_ordinary_alias_and_regeneration_share_key_in_both_orders(
    db_session: AsyncSession,
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    scope: str,
    regeneration_first: bool,
) -> None:
    now = datetime.now(UTC)
    seed, source = await _seed_claimable_full_pipeline(db_session, idempotency_key="original", snapshot_as_of=now)
    repo = ChildRepository(db_session)
    claim = await repo.claim_generation(
        generation_id=source.generation_id, task_id="offline", now=now, lease_duration=timedelta(minutes=5)
    )
    assert claim is not None
    await db_session.commit()
    ready = await run_claimed_full_generation(db_session, claim=claim, provider=CountingProvider(), now=now)
    assert ready.report_id is not None and ready.status == "ready"
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)
    pids = _independent_requests(db_session)
    entered, release = asyncio.Event(), asyncio.Event()
    method = "create_generation_idempotently" if regeneration_first else "reuse_ordinary_generation"
    original = getattr(ChildRepository, method)

    async def pause(self: ChildRepository, **kwargs: object) -> object:
        result = await original(self, **kwargs)
        entered.set()
        await asyncio.wait_for(release.wait(), 8)
        return result

    monkeypatch.setattr(ChildRepository, method, pause)
    headers = {"Idempotency-Key": "shared-key"}

    async def post() -> Response:
        return await client.post(REPORTS, json=_payload(seed), headers=headers)

    async def regenerate() -> Response:
        return await client.post(f"{REPORTS}/{ready.report_id}/regenerate", json={"scope": scope}, headers=headers)

    first, second = await _race_requests(
        db_session=db_session,
        pids=pids,
        inserted=entered,
        release=release,
        first_request=regenerate if regeneration_first else post,
        second_request=post if regeneration_first else regenerate,
        expected_lock_key=f"child-generation-idempotency:{seed.owner_id}:full_report:shared-key",
    )
    assert first.status_code == 202, first.text
    assert second.status_code == 409, second.text
    assert second.json() == {"detail": "Idempotency key was already used for another target"}
    assert (await (regenerate if regeneration_first else post)()).json() == first.json()
    assert (await (post if regeneration_first else regenerate)()).status_code == 409
    accepted_id = UUID(first.json()["generation_id"])
    generations = set(await db_session.scalars(select(models.ChildGeneration.generation_id)))
    assert generations == {ready.generation_id, accepted_id}
    assert dispatches == ([accepted_id] if regeneration_first and scope == "full_pair" else [])


async def _exhaust_prefoundation(db_session: AsyncSession) -> tuple[LifecycleSeed, models.ChildGeneration]:
    now = datetime.now(UTC)
    seed, source = await _seed_claimable_full_pipeline(db_session, idempotency_key="original", snapshot_as_of=now)
    repo = ChildRepository(db_session)
    claim = await repo.claim_generation(
        generation_id=source.generation_id, task_id="offline", now=now, lease_duration=timedelta(minutes=5)
    )
    assert claim is not None
    failed = await repo.release_generation_for_retry(
        generation_id=source.generation_id,
        claim_token=claim.claim_token,
        now=now,
        retry_base_seconds=1,
        max_attempts=1,
        error_code="child_generation_transient_failure",
    )
    assert failed.status == "failed" and failed.report_id is None
    await db_session.commit()
    return seed, failed


@pytest.mark.parametrize(
    ("old_state", "new_state", "selected_index", "can_retry"),
    [
        ("failed", "failed", 1, True),
        ("failed", "same_timestamp_failure", None, True),
        ("failed", "unfinished_failure", 0, True),
        ("failed", "queued", 1, False),
        ("queued", "failed", 0, False),
        ("failed", "ready", 1, False),
        ("ready", "failed", 0, False),
        ("failed", "narrative_failed", 1, False),
        ("ready", "queued", 0, False),
    ],
)
async def test_historical_generations_share_canonical_target_for_fresh_posts_and_retry(
    db_session: AsyncSession,
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    old_state: str,
    new_state: str,
    selected_index: int | None,
    can_retry: bool,
) -> None:
    now = datetime.now(UTC)
    seed, older = await _seed_claimable_full_pipeline(db_session, idempotency_key="legacy-0", snapshot_as_of=now)
    repo = ChildRepository(db_session)
    # Create the pre-dedup shape with two independent accepted primary keys on the same pins.
    newer = (
        await repo.create_generation_idempotently(
            owner_user_id=seed.owner_id,
            child_profile_id=seed.child_id,
            parent_chart_id=seed.parent_chart_id,
            child_chart_version_id=older.child_chart_version_id,
            questionnaire_session_id=seed.questionnaire_id,
            operation="full_report",
            idempotency_key="legacy-1",
        )
    ).generation
    generations = (older, newer)
    for index, (generation, state) in enumerate(zip(generations, (old_state, new_state), strict=True)):
        generation.created_at = now - timedelta(minutes=2 if selected_index is None else 2 - index)
        if state in {"failed", "unfinished_failure", "same_timestamp_failure"}:
            generation.status = "failed"
            generation.finished_at = None if state == "unfinished_failure" else now
            generation.last_error_code = "child_generation_permanent_failure"
    await db_session.commit()

    for generation, state in zip(generations, (old_state, new_state), strict=True):
        if state in {"ready", "narrative_failed"}:
            claim = await repo.claim_generation(
                generation_id=generation.generation_id, task_id="offline", now=now, lease_duration=timedelta(minutes=5)
            )
            assert claim is not None
            await db_session.commit()
            outcome = await run_claimed_full_generation(
                db_session,
                claim=claim,
                provider=CountingProvider() if state == "ready" else DisabledChildSegmentProvider(),
                now=now,
            )
            assert outcome.status == state and outcome.report_id is not None

    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)

    async def ordinary(key: str) -> Response:
        return await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": key})

    async def retry(generation_id: UUID, key: str) -> Response:
        return await client.post(f"/api/v1/child/generations/{generation_id}/retry", headers={"Idempotency-Key": key})

    ids = (older.generation_id, newer.generation_id)
    if selected_index is None:
        selected_index = ids.index(max(ids))
    for index, generation_id in enumerate(ids):
        status = await client.get(f"/api/v1/child/generations/{generation_id}")
        assert status.status_code == 200, status.text
        assert status.json()["can_retry"] is (index == selected_index and can_retry)
    assert dispatches == []
    fresh = await ordinary("fresh")
    assert fresh.status_code == 202, fresh.text
    fresh_id = UUID(fresh.json()["generation_id"])
    if can_retry:
        if old_state == new_state == "failed":
            denied = await retry(ids[0], "older-before-replacement")
            assert denied.status_code == 409, denied.text
            await db_session.rollback()
        replacement = await retry(fresh_id, "retry-canonical")
        assert replacement.status_code == 202, replacement.text
        successor = UUID(replacement.json()["generation_id"])
        assert successor not in ids
        assert (await ordinary("after-retry")).json() == replacement.json()
        assert (await retry(fresh_id, "retry-canonical")).json() == replacement.json()
        denied = await retry(fresh_id, "second-successor")
        assert denied.status_code == 409, denied.text
        await db_session.rollback()
        assert dispatches == [successor]
    else:
        assert dispatches == []
    assert fresh_id == ids[selected_index]
    for index, generation_id in enumerate(ids):
        replay = await ordinary(f"legacy-{index}")
        assert replay.status_code == 202, replay.text
        assert UUID(replay.json()["generation_id"]) == generation_id
        if index != selected_index or not can_retry:
            denied = await retry(generation_id, f"retry-legacy-{index}")
            assert denied.status_code == 409, denied.text
            await db_session.rollback()
    assert (await ordinary("fresh")).json() == fresh.json()
    assert set(await db_session.scalars(select(models.ChildGeneration.generation_id))) == set(ids) | set(dispatches)


async def test_retry_eligibility_status_is_private_and_does_not_take_write_fences(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed, source = await _exhaust_prefoundation(db_session)
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)
    await db_session.execute(text("SET TRANSACTION READ ONLY"))
    path = f"/api/v1/child/generations/{source.generation_id}"
    status = await client.get(path)
    assert status.status_code == 200 and status.json()["can_retry"] is True
    assert status.headers["Cache-Control"] == "private, no-store"
    assert not await db_session.scalar(
        text("SELECT EXISTS (SELECT FROM pg_locks WHERE pid = pg_backend_pid() AND locktype = 'advisory')")
    )
    monkeypatch.setattr(settings, "CHILD_REPORT_ENABLED", False)
    status = await client.get(path)
    assert status.status_code == 200 and status.json()["can_retry"] is False
    assert dispatches == []


@pytest.mark.parametrize("complete_successor", [False, True])
async def test_explicit_prefoundation_retry_preserves_original_replay(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch, complete_successor: bool
) -> None:
    seed, source = await _exhaust_prefoundation(db_session)
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)

    async def ordinary(key: str) -> Response:
        return await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": key})

    alias = await ordinary("old-alias")
    status_path = f"/api/v1/child/generations/{source.generation_id}"
    path = f"{status_path}/retry"
    status = await client.get(status_path)
    assert status.status_code == 200 and status.json()["can_retry"] is True
    accepted = await client.post(path, headers={"Idempotency-Key": "explicit-retry"})
    assert accepted.status_code == 202, accepted.text
    assert alias.status_code == 202, alias.text
    assert alias.json()["generation_id"] == str(source.generation_id)
    successor = UUID(accepted.json()["generation_id"])
    assert successor != source.generation_id
    assert accepted.json() == {
        "generation_id": str(successor),
        "status": "queued",
        "report_id": None,
        "source_report_id": None,
    }
    expected_replay = accepted.json()
    if complete_successor:
        now = datetime.now(UTC)
        claim = await ChildRepository(db_session).claim_generation(
            generation_id=successor, task_id="offline", now=now, lease_duration=timedelta(minutes=5)
        )
        assert claim is not None
        await db_session.commit()
        outcome = await run_claimed_full_generation(db_session, claim=claim, provider=CountingProvider(), now=now)
        assert outcome.status == "ready" and outcome.report_id is not None
        expected_replay = {**expected_replay, "status": "ready", "report_id": str(outcome.report_id)}
    status = await client.get(status_path)
    assert status.status_code == 200 and status.json()["can_retry"] is False
    assert status.json()["status"] == "failed" and status.json()["report_id"] is None
    replay = await client.post(path, headers={"Idempotency-Key": "explicit-retry"})
    assert replay.status_code == 202 and replay.json() == expected_replay
    ordinary_conflict = await ordinary("explicit-retry")
    assert ordinary_conflict.status_code == 409, ordinary_conflict.text
    await db_session.rollback()
    different_key = await client.post(path, headers={"Idempotency-Key": "do-not-repeat"})
    assert different_key.status_code == 409, different_key.text
    await db_session.rollback()
    for key in ("original", "old-alias"):
        assert (await ordinary(key)).json() == alias.json()
    assert (await ordinary("fresh-reload")).json() == expected_replay
    # Verify an ordinary alias to a retry stays valid on exact replay.
    assert (await ordinary("fresh-reload")).json() == expected_replay
    assert dispatches == [successor]


async def test_retry_chain_replays_exact_request_after_its_successor_is_replaced(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed, source = await _exhaust_prefoundation(db_session)
    source_id = source.generation_id
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)

    async def retry(generation_id: UUID, key: str) -> Response:
        return await client.post(f"/api/v1/child/generations/{generation_id}/retry", headers={"Idempotency-Key": key})

    first = await retry(source_id, "retry-first")
    assert first.status_code == 202, first.text
    first_id = UUID(first.json()["generation_id"])
    pinned = await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": "pinned"})
    assert pinned.status_code == 202 and pinned.json() == first.json()
    now = datetime.now(UTC)
    repo = ChildRepository(db_session)
    claim = await repo.claim_generation(
        generation_id=first_id, task_id="offline", now=now, lease_duration=timedelta(minutes=5)
    )
    assert claim is not None
    await repo.release_generation_for_retry(
        generation_id=first_id,
        claim_token=claim.claim_token,
        now=now,
        retry_base_seconds=1,
        max_attempts=1,
        error_code="child_generation_transient_failure",
    )
    await db_session.commit()

    second = await retry(first_id, "retry-second")
    assert second.status_code == 202, second.text
    second_id = UUID(second.json()["generation_id"])
    replay = await retry(source_id, "retry-first")
    assert replay.status_code == 202 and replay.json() == {**first.json(), "status": "failed"}
    assert (await retry(first_id, "retry-second")).json() == second.json()
    pinned_replay = await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": "pinned"})
    assert pinned_replay.status_code == 202 and pinned_replay.json() == replay.json()
    fresh = await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": "fresh"})
    assert fresh.status_code == 202 and fresh.json() == second.json()
    assert dispatches == [first_id, second_id]


@pytest.mark.parametrize("same_key", [False, True])
async def test_parallel_prefoundation_retry_commits_one_successor(
    db_session: AsyncSession,
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    same_key: bool,
) -> None:
    seed, source = await _exhaust_prefoundation(db_session)
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)
    pids = _independent_requests(db_session)
    entered, release = asyncio.Event(), asyncio.Event()
    original = ChildRepository.create_generation_idempotently

    async def pause(self: ChildRepository, **kwargs: Any) -> ChildGenerationCreateResult:
        result = await original(self, **kwargs)
        entered.set()
        await asyncio.wait_for(release.wait(), 8)
        return result

    monkeypatch.setattr(ChildRepository, "create_generation_idempotently", pause)
    source_id = source.generation_id
    path = f"/api/v1/child/generations/{source_id}/retry"

    async def first_request() -> Response:
        return await client.post(path, headers={"Idempotency-Key": "retry-first"})

    async def second_request() -> Response:
        return await client.post(path, headers={"Idempotency-Key": "retry-first" if same_key else "retry-second"})

    first, second = await _race_requests(
        db_session=db_session,
        pids=pids,
        inserted=entered,
        release=release,
        first_request=first_request,
        second_request=second_request,
    )
    assert first.status_code == 202, first.text
    assert second.status_code == (202 if same_key else 409), second.text
    if same_key:
        assert second.json() == first.json()
    successor = UUID(first.json()["generation_id"])
    assert dispatches == [successor]
    rows = await db_session.execute(select(models.ChildGeneration.generation_id, models.ChildGeneration.status))
    assert dict(rows.tuples().all()) == {source_id: "failed", successor: "queued"}


@pytest.mark.parametrize("retry_first", [False, True])
async def test_explicit_retry_and_ordinary_alias_share_key_in_both_orders(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch, retry_first: bool
) -> None:
    seed, source = await _exhaust_prefoundation(db_session)
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)
    pids = _independent_requests(db_session)
    entered, release = asyncio.Event(), asyncio.Event()
    method = "create_generation_idempotently" if retry_first else "reuse_ordinary_generation"
    original = getattr(ChildRepository, method)

    async def pause(self: ChildRepository, **kwargs: object) -> object:
        result = await original(self, **kwargs)
        entered.set()
        await asyncio.wait_for(release.wait(), 8)
        return result

    monkeypatch.setattr(ChildRepository, method, pause)
    headers = {"Idempotency-Key": "shared-retry-key"}
    source_id = source.generation_id
    path = f"/api/v1/child/generations/{source_id}/retry"

    async def post() -> Response:
        return await client.post(REPORTS, json=_payload(seed), headers=headers)

    async def retry() -> Response:
        return await client.post(path, headers=headers)

    winner, loser = (retry, post) if retry_first else (post, retry)
    accepted, conflict = await _race_requests(
        db_session=db_session,
        pids=pids,
        inserted=entered,
        release=release,
        first_request=winner,
        second_request=loser,
        expected_lock_key=f"child-generation-idempotency:{seed.owner_id}:full_report:shared-retry-key",
    )
    assert accepted.status_code == 202, accepted.text
    assert conflict.status_code == 409, conflict.text
    assert conflict.json() == {"detail": "Idempotency key was already used for another target"}
    assert (await winner()).json() == accepted.json()
    assert (await loser()).status_code == 409
    accepted_id = UUID(accepted.json()["generation_id"])
    assert (accepted_id != source_id) is retry_first
    assert set(await db_session.scalars(select(models.ChildGeneration.generation_id))) == {
        source_id,
        accepted_id,
    }
    assert dispatches == ([accepted_id] if retry_first else [])


async def test_retry_rejects_foreign_locked_and_changed_lineage_without_dispatch(
    db_session: AsyncSession,
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    seed, source = await _exhaust_prefoundation(db_session)
    dispatches = _configure_http(monkeypatch, uuid4())
    source_id = source.generation_id
    status_path = f"/api/v1/child/generations/{source_id}"
    path = f"{status_path}/retry"
    headers = {"Idempotency-Key": "explicit-retry"}
    foreign = await client.post(path, headers=headers)
    missing = await client.post(f"/api/v1/child/generations/{uuid4()}/retry", headers=headers)
    assert foreign.status_code == missing.status_code == 404
    assert foreign.json() == missing.json()
    foreign_status = await client.get(status_path)
    missing_status = await client.get(f"/api/v1/child/generations/{uuid4()}")
    assert foreign_status.status_code == missing_status.status_code == 404
    assert foreign_status.json() == missing_status.json()
    app.dependency_overrides[get_current_user] = lambda: seed.owner_id
    denied = await client.post(path, headers=headers)
    assert denied.status_code == 402, denied.text
    assert (await client.get(status_path)).status_code == 402
    await db_session.rollback()
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    previous = await db_session.get(models.ChildQuestionnaireSession, seed.questionnaire_id)
    assert previous is not None
    db_session.add(
        models.ChildQuestionnaireSession(
            owner_user_id=seed.owner_id,
            child_profile_id=seed.child_id,
            age_snapshot_id=previous.age_snapshot_id,
            status="completed",
            selected_question_keys=previous.selected_question_keys,
            questionnaire_version=previous.questionnaire_version,
            answer_version=previous.answer_version,
            context_version=previous.context_version,
            consent_version=previous.consent_version,
            completion_idempotency_key="newer",
            answers_hash="n" * 64,
            completed_at=datetime.now(UTC),
        )
    )
    await db_session.commit()
    status = await client.get(status_path)
    assert status.status_code == 200 and status.json()["can_retry"] is False
    stale = await client.post(path, headers=headers)
    assert stale.status_code == 409, stale.text
    assert dispatches == []
    assert (await db_session.scalars(select(models.ChildGeneration.generation_id))).all() == [source_id]


async def test_legacy_overlapping_keys_replay_only_their_accepted_targets(
    db_session: AsyncSession,
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    now = datetime.now(UTC)
    seed, source = await _seed_claimable_full_pipeline(db_session, idempotency_key="legacy-key", snapshot_as_of=now)
    claim = await ChildRepository(db_session).claim_generation(
        generation_id=source.generation_id, task_id="offline", now=now, lease_duration=timedelta(minutes=5)
    )
    assert claim is not None
    await db_session.commit()
    ready = await run_claimed_full_generation(db_session, claim=claim, provider=CountingProvider(), now=now)
    assert ready.report_id is not None

    def no_dispatch(*, generation_id: UUID) -> str:
        raise AssertionError(f"Unexpected dispatch {generation_id}")

    # Model the legal stored overlap from the previous per-operation writers.
    narrative = await accept_narrative_retry_generation(
        db_session,
        owner_user_id=seed.owner_id,
        child_profile_id=seed.child_id,
        source_report_id=ready.report_id,
        idempotency_key="legacy-key",
        scope="narrative_all",
        dispatcher=no_dispatch,
    )
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)
    headers = {"Idempotency-Key": "legacy-key"}
    ordinary = await client.post(REPORTS, json=_payload(seed), headers=headers)
    assert ordinary.status_code == 202 and ordinary.json()["generation_id"] == str(source.generation_id)
    path = f"{REPORTS}/{ready.report_id}/regenerate"
    replay = await client.post(path, json={"scope": "narrative_all"}, headers=headers)
    assert replay.status_code == 202 and replay.json()["generation_id"] == str(narrative.generation_id)
    assert (await client.post(path, json={"scope": "full_pair"}, headers=headers)).status_code == 409
    assert dispatches == []


@pytest.mark.parametrize("terminal", ["failed", "narrative_failed"])
async def test_failed_generation_does_not_restart_on_ordinary_post(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch, terminal: str
) -> None:
    now = datetime.now(UTC)
    seed, generation = await _seed_claimable_full_pipeline(db_session, idempotency_key="original", snapshot_as_of=now)
    if terminal == "narrative_failed":
        claim = await ChildRepository(db_session).claim_generation(
            generation_id=generation.generation_id, task_id="offline", now=now, lease_duration=timedelta(minutes=5)
        )
        assert claim is not None
        await db_session.commit()
        outcome = await run_claimed_full_generation(
            db_session, claim=claim, provider=DisabledChildSegmentProvider(), now=now
        )
        assert outcome.status == terminal and outcome.report_id is not None
    else:
        await db_session.execute(
            update(models.ChildGeneration).where(models.ChildGeneration.id == generation.id).values(status=terminal)
        )
        await db_session.commit()
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)

    replay = await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": "reload"})
    assert replay.status_code == 202, replay.text
    assert replay.json()["generation_id"] == str(generation.generation_id)
    assert replay.json()["status"] == terminal
    rejected = await client.post(
        f"/api/v1/child/generations/{generation.generation_id}/retry", headers={"Idempotency-Key": "try"}
    )
    assert rejected.status_code == 409, rejected.text
    assert dispatches == []


async def test_changed_parent_chart_creates_new_generation_but_both_previous_keys_stay_pinned(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed_lifecycle(db_session)
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)

    async def post(key: str) -> UUID:
        response = await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": key})
        assert response.status_code == 202, response.text
        return UUID(response.json()["generation_id"])

    original = await post("original")
    assert await post("alias") == original
    first_chart = await db_session.get(NatalChart, seed.parent_chart_id)
    assert first_chart is not None
    chart = NatalChart(
        user_id=first_chart.user_id,
        profile_id=first_chart.profile_id,
        engine_version=first_chart.engine_version,
        input_hash="n" * 64,
        birth_datetime_utc=first_chart.birth_datetime_utc,
        timezone=first_chart.timezone,
        latitude=first_chart.latitude,
        longitude=first_chart.longitude,
        house_system=first_chart.house_system,
        calculation_payload=first_chart.calculation_payload,
    )
    db_session.add(chart)
    await db_session.commit()

    changed = await post("new-input")
    assert changed != original
    assert await post("original") == await post("alias") == original
    assert await post("new-input-reload") == changed
    assert dispatches == [original, changed]
    assert set(
        (
            await db_session.execute(
                select(models.ChildGeneration.generation_id, models.ChildGeneration.parent_chart_id)
            )
        ).tuples()
    ) == {(original, seed.parent_chart_id), (changed, chart.id)}


async def test_original_and_alias_keys_conflict_on_different_completed_questionnaire(
    db_session: AsyncSession, client: AsyncClient, monkeypatch: pytest.MonkeyPatch
) -> None:
    seed = await _seed_lifecycle(db_session)
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    dispatches = _configure_http(monkeypatch, seed.owner_id)
    previous = await db_session.get(models.ChildQuestionnaireSession, seed.questionnaire_id)
    assert previous is not None
    questionnaire = models.ChildQuestionnaireSession(
        owner_user_id=seed.owner_id,
        child_profile_id=seed.child_id,
        age_snapshot_id=previous.age_snapshot_id,
        status="completed",
        selected_question_keys=previous.selected_question_keys,
        questionnaire_version=previous.questionnaire_version,
        answer_version=previous.answer_version,
        context_version=previous.context_version,
        consent_version=previous.consent_version,
        completion_idempotency_key="changed-answers",
        answers_hash="x" * 64,
        completed_at=datetime.now(UTC),
    )
    db_session.add(questionnaire)
    await db_session.commit()

    original = await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": "original"})
    assert original.status_code == 202, original.text
    alias = await client.post(REPORTS, json=_payload(seed), headers={"Idempotency-Key": "alias"})
    assert alias.status_code == 202 and alias.json() == original.json()
    changed_payload = _payload(seed) | {"questionnaire_session_id": str(questionnaire.id)}
    for key in ("original", "alias"):
        conflict = await client.post(REPORTS, json=changed_payload, headers={"Idempotency-Key": key})
        assert conflict.status_code == 409, conflict.text
        await db_session.rollback()

    changed = await client.post(REPORTS, json=changed_payload, headers={"Idempotency-Key": "changed"})
    assert changed.status_code == 202, changed.text
    assert changed.json()["generation_id"] != original.json()["generation_id"]
    assert dispatches == [UUID(original.json()["generation_id"]), UUID(changed.json()["generation_id"])]
