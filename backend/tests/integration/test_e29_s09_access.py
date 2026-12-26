"""Mounted Self routes, real JWT and socket-only migrated PostgreSQL."""

import asyncio
import re
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from sqlalchemy import event, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1 import api_router
from app.core.security import create_access_token
from app.dependencies import get_db
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.access import BASIC_REPORT_TYPE, REPORT_ROUTE_ACCESS_CONTRACT, ReportRouteAccessContract
from app.modules.authorization.report_access import ReportAccessDecision, ReportAccessPolicy
from app.modules.profiles.models import PersonProfile, ProfileActiveNatalReport
from app.modules.users.models import User
from tests.integration.test_e29_s04 import owner
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import (
    jobs_template as jobs_template,
)
from tests.integration.test_e29_s08 import (
    private_pg as private_pg,
)
from tests.integration.test_e29_s08 import (
    sessions as sessions,
)
from tests.integration.test_e29_s08_worker import seed


@pytest.fixture
async def client(sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[AsyncClient]:
    app = FastAPI()
    app.include_router(api_router, prefix="/api/v1")

    async def database() -> AsyncIterator[AsyncSession]:
        async with sessions() as db:
            yield db

    app.dependency_overrides[get_db] = database
    monkeypatch.setattr("app.dependencies.is_token_blacklisted", AsyncMock(return_value=False))
    async with AsyncClient(transport=ASGITransport(app=app), base_url="http://test") as http:
        yield http


async def legacy(sessions: Sessions) -> tuple[UUID, UUID, UUID, UUID]:
    async with sessions.begin() as db:
        uid, pid = await owner(db)
        await db.execute(update(User).where(User.id == uid).values(is_verified=True, account_tier="free"))
        chart = m.NatalChart(
            user_id=uid,
            profile_id=pid,
            engine_version="fixture",
            input_hash=uuid4().hex,
            birth_datetime_utc=datetime.now(UTC),
            timezone="UTC",
            latitude=1,
            longitude=1,
        )
        db.add(chart)
        await db.flush()
        gid = uuid4()
        report = m.NatalReport(
            chart_id=chart.id, generation_id=gid, status="complete", narrative_payload={"private": "secret"}
        )
        db.add_all([report, m.NatalInfographicData(chart_id=chart.id)])
        await db.flush()
        db.add(m.NatalReportGeneration(user_id=uid, profile_id=pid, generation_id=gid, report_id=report.id))
        return uid, pid, report.id, gid


@pytest.fixture
async def sql(sessions: Sessions) -> AsyncIterator[list[str]]:
    statements: list[str] = []

    def record(_conn: object, _cursor: object, statement: str, *args: object) -> None:
        statements.append(statement)

    engine = sessions.kw["bind"].sync_engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield statements
    finally:
        event.remove(engine, "before_cursor_execute", record)


def metadata_only(sql: list[str]) -> None:
    for statement in sql:
        assert statement.startswith("SELECT")
        columns = re.findall(r"(?:astrotype_v2_\w+|self_v3_\w+|person_profiles)\.(\w+|\*)", statement)
        assert set(columns) <= {
            "id",
            "chart_id",
            "profile_id",
            "user_id",
            "generation_id",
            "report_id",
            "edition_id",
        }, statement


@pytest.mark.parametrize("route", REPORT_ROUTE_ACCESS_CONTRACT, ids=lambda route: route.path)
async def test_e29_09_06_access(
    route: ReportRouteAccessContract,
    client: AsyncClient,
    sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    sql: list[str],
) -> None:
    uid, pid, rid, gid = await legacy(sessions)
    other, _, _, _ = await legacy(sessions)
    send = Mock()
    pdf = Mock(return_value=b"%PDF-test")
    monkeypatch.setattr("workers.tasks.astrotype_v2.generate_natal_report_v2.delay", send)
    monkeypatch.setattr("app.modules.astrotype_v2.router.generate_v2_report_pdf", pdf)
    token = create_access_token(str(uid))[0]

    async def request(jwt: str | None, *, missing: bool = False, denied: bool = True) -> tuple[int, bytes]:
        sql.clear()
        path = "/api" + route.path.format(
            report_id=uuid4() if missing else rid, generation_id=uuid4() if missing else gid
        )
        response = await client.request(
            route.method,
            path,
            headers={"Authorization": f"Bearer {jwt}"} if jwt else {},
            json={"profile_id": str(uuid4() if missing else pid)} if route.operation == "create" else None,
        )
        if denied:
            metadata_only(sql)
            send.assert_not_called()
            pdf.assert_not_called()
        return response.status_code, response.content

    assert (await request(None))[0] == 401
    foreign = await request(create_access_token(str(other))[0])
    assert foreign[0] == 404 and foreign == await request(token, missing=True)
    with monkeypatch.context() as patch:
        check = AsyncMock(return_value=ReportAccessDecision(False, BASIC_REPORT_TYPE, "locked"))
        patch.setattr(ReportAccessPolicy, "check", check)
        assert await request(token, missing=True) == foreign
        check.assert_not_awaited()
        assert (await request(token))[0] == 403
        check.assert_awaited_once_with(uid, BASIC_REPORT_TYPE)
    status, _ = await request(token, denied=False)
    assert status == (202 if route.operation == "regenerate" else 200)
    assert send.call_count == int(route.operation == "regenerate")
    assert pdf.call_count == int(route.operation == "export")
    send.reset_mock()
    pdf.reset_mock()
    async with sessions.begin() as db:
        await db.execute(update(User).where(User.id == uid).values(is_verified=False))
    assert (await request(token))[0] == 403
    async with sessions.begin() as db:
        await db.execute(update(User).where(User.id == uid).values(is_verified=True))
        await db.execute(update(PersonProfile).where(PersonProfile.id == pid).values(user_id=other))
    assert await request(token) == foreign


@pytest.mark.parametrize("route", REPORT_ROUTE_ACCESS_CONTRACT, ids=lambda route: route.path)
@pytest.mark.parametrize("edition", ["v2", "v3"])
async def test_revocation_after_auth(
    route: ReportRouteAccessContract,
    edition: str,
    client: AsyncClient,
    sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    sql: list[str],
) -> None:
    if edition == "v2":
        uid, pid, rid, gid = await legacy(sessions)
        revoke, expected = {"is_verified": False}, 403
    else:
        rid, _ = await seed(sessions)
        async with sessions.begin() as db:
            job = (await db.scalars(select(m.SelfJobV3).where(m.SelfJobV3.edition_id == rid))).one()
            uid, pid, gid = job.user_id, job.profile_id, job.id
            await db.execute(update(User).where(User.id == uid).values(is_verified=True))
        revoke, expected = {"is_active": False}, 401
    send, pdf = Mock(), Mock(return_value=b"%PDF-test")
    monkeypatch.setattr("workers.tasks.astrotype_v2.generate_natal_report_v2.delay", send)
    monkeypatch.setattr("app.modules.astrotype_v2.router.generate_v2_report_pdf", pdf)
    body: dict[str, object] | None = None
    if route.operation == "create":
        body = {"profile_id": str(pid), "force": True}
    elif edition == "v3" and route.operation == "regenerate":
        body = {"scope": "failed_only", "generation_id": str(gid)}
    client.cookies.set("access_token", create_access_token(str(uid))[0])
    path = "/api" + route.path.format(report_id=rid, generation_id=gid)
    # Auth sees the committed active row. Release the revoker only when the
    # request is waiting for its lock (or has incorrectly finished already).
    async with asyncio.timeout(10), asyncio.TaskGroup() as group, sessions.begin() as writer:
        await writer.execute(update(User).where(User.id == uid).values(**revoke))
        sql.clear()
        request = group.create_task(client.request(route.method, path, json=body))
        blocked = text(
            "SELECT EXISTS (SELECT FROM pg_locks WHERE NOT granted AND pg_backend_pid() = ANY(pg_blocking_pids(pid)))"
        )
        while not request.done() and not await writer.scalar(blocked):  # noqa: ASYNC110 - PostgreSQL wait graph
            await asyncio.sleep(0.01)
    assert request.result().status_code == expected
    metadata_only(sql)
    send.assert_not_called()
    pdf.assert_not_called()


@pytest.mark.parametrize("revoke", ["inactive", "unverified", "transfer"])
async def test_revocation_between_commit_and_dispatch(
    client: AsyncClient, sessions: Sessions, monkeypatch: pytest.MonkeyPatch, revoke: str
) -> None:
    uid, pid, _, gid = await legacy(sessions)
    other, _, _, _ = await legacy(sessions)
    commit = AsyncSession.commit

    async def commit_then_revoke(db: AsyncSession) -> None:
        await commit(db)
        async with sessions.begin() as writer:
            if revoke == "transfer":
                await writer.execute(update(PersonProfile).where(PersonProfile.id == pid).values(user_id=other))
            else:
                field = "is_active" if revoke == "inactive" else "is_verified"
                await writer.execute(update(User).where(User.id == uid).values({field: False}))

    monkeypatch.setattr(AsyncSession, "commit", commit_then_revoke)
    send = Mock()
    monkeypatch.setattr("workers.tasks.astrotype_v2.generate_natal_report_v2.delay", send)
    client.cookies.set("access_token", create_access_token(str(uid))[0])
    response = await client.post("/api/v1/astrotype-v2/reports", json={"profile_id": str(pid), "force": True})
    send.assert_not_called()
    assert response.status_code == {"inactive": 401, "unverified": 403, "transfer": 404}[revoke]
    async with sessions() as reader:
        job = m.NatalReportGeneration
        failed = (await reader.scalars(select(job).where(job.user_id == uid, job.generation_id != gid))).one()
        assert failed.status == "failed" and failed.celery_task_id is None


@pytest.mark.parametrize("publish_error", [False, True])
@pytest.mark.parametrize("revoke", ["inactive", "unverified", "transfer"])
async def test_revocation_after_dispatch(
    client: AsyncClient,
    sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    sql: list[str],
    publish_error: bool,
    revoke: str,
) -> None:
    uid, pid, _, _ = await legacy(sessions)
    other, _, _, _ = await legacy(sessions)
    send = Mock(side_effect=RuntimeError("broker unavailable") if publish_error else None)
    monkeypatch.setattr("workers.tasks.astrotype_v2.generate_natal_report_v2.delay", send)
    begin = AsyncSession.begin
    revoked = False

    @asynccontextmanager
    async def revoke_after_dispatch(db: AsyncSession) -> AsyncIterator[None]:
        nonlocal revoked
        async with begin(db):
            yield
        if send.called and not revoked:
            async with sessions() as writer:
                if revoke == "transfer":
                    await writer.execute(update(PersonProfile).where(PersonProfile.id == pid).values(user_id=other))
                else:
                    field = "is_active" if revoke == "inactive" else "is_verified"
                    await writer.execute(update(User).where(User.id == uid).values({field: False}))
                await writer.commit()
            revoked = True
            sql.clear()

    monkeypatch.setattr(AsyncSession, "begin", revoke_after_dispatch)
    client.cookies.set("access_token", create_access_token(str(uid))[0])
    response = await client.post("/api/v1/astrotype-v2/reports", json={"profile_id": str(pid), "force": True})
    send.assert_called_once()
    assert revoked
    metadata_only([statement for statement in sql if statement.startswith("SELECT")])
    assert response.status_code == {"inactive": 401, "unverified": 403, "transfer": 404}[revoke]
    async with sessions() as reader:
        job = m.NatalReportGeneration
        gid = UUID(send.call_args.kwargs["generation_id"])
        state = await reader.scalar(select(job.status).where(job.generation_id == gid))
        assert state == ("failed" if publish_error else "queued")


async def test_e29_09_06_foreign_links(client: AsyncClient, sessions: Sessions, sql: list[str]) -> None:
    uid, pid, rid, gid = await legacy(sessions)
    _, _, foreign, _ = await legacy(sessions)
    async with sessions.begin() as db:
        db.add(ProfileActiveNatalReport(user_id=uid, profile_id=pid, report_id=foreign))
        await db.execute(
            update(m.NatalReportGeneration)
            .where(m.NatalReportGeneration.generation_id == gid)
            .values(report_id=foreign)
        )
    client.cookies.set("access_token", create_access_token(str(uid))[0])
    base = "/api/v1/astrotype-v2/reports"
    sql.clear()
    status = await client.get(f"{base}/generations/{gid}")
    assert status.status_code == 404
    metadata_only(sql)
    opened = await client.post(base, json={"profile_id": str(pid)})
    assert opened.json()["report_id"] == str(rid)


@pytest.mark.parametrize("route", REPORT_ROUTE_ACCESS_CONTRACT[1:], ids=lambda route: route.path)
async def test_e29_09_06_candidate(
    route: ReportRouteAccessContract,
    client: AsyncClient,
    sessions: Sessions,
    monkeypatch: pytest.MonkeyPatch,
    sql: list[str],
) -> None:
    rid, _ = await seed(sessions)
    async with sessions.begin() as db:
        uid = (await db.scalars(select(m.SelfEditionV3.user_id).where(m.SelfEditionV3.id == rid))).one()
        await db.execute(update(User).where(User.id == uid).values(is_verified=True))
        gid = await db.scalar(select(m.SelfJobV3.id).where(m.SelfJobV3.edition_id == rid))
        assert gid is not None
    other, _, legacy_id, _ = await legacy(sessions)
    send = Mock()
    monkeypatch.setattr("workers.tasks.astrotype_v2.generate_natal_report_v2.delay", send)

    async def request(user: UUID | None, report: UUID, job: UUID) -> tuple[int, bytes]:
        sql.clear()
        path = "/api" + route.path.format(report_id=report, generation_id=job)
        response = await client.request(
            route.method,
            path,
            headers={"Cookie": "access_token=" + create_access_token(str(user))[0]} if user else {},
            json={"scope": "failed_only", "generation_id": str(job)} if route.operation == "regenerate" else None,
        )
        send.assert_not_called()
        if response.status_code != 200:
            metadata_only(sql)
        return response.status_code, response.content

    assert (await request(None, rid, gid))[0] == 401
    foreign = await request(other, rid, gid)
    assert foreign[0] == 404 and foreign == await request(uid, uuid4(), uuid4())
    if route.operation == "regenerate":
        assert await request(other, legacy_id, gid) == await request(other, legacy_id, uuid4())
        assert (await request(other, legacy_id, gid))[0] == 404
    with monkeypatch.context() as patch:
        check = AsyncMock(return_value=ReportAccessDecision(False, BASIC_REPORT_TYPE, "locked"))
        patch.setattr(ReportAccessPolicy, "check", check)
        assert (await request(uid, rid, gid))[0] == 403
        check.assert_awaited_once_with(uid, BASIC_REPORT_TYPE)
    assert (await request(uid, rid, gid))[0] == (200 if route.operation in {"status", "read"} else 409)
    async with sessions.begin() as db:
        await db.execute(update(User).where(User.id == uid).values(is_active=False))
    assert (await request(uid, rid, gid))[0] == 401
