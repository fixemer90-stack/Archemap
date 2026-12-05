from __future__ import annotations

import errno
import socket
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, nullcontext
from typing import Any
from uuid import uuid4

import asyncpg  # type: ignore[import-untyped]
import pytest
from fastapi import FastAPI
from httpx import ASGITransport, AsyncClient
from opentelemetry.instrumentation.fastapi import FastAPIInstrumentor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import SimpleSpanProcessor
from opentelemetry.sdk.trace.export.in_memory_span_exporter import InMemorySpanExporter
from sqlalchemy import event, func, select, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import ORMExecuteState, Session, sessionmaker
from sqlalchemy.pool import NullPool

from app.api.v1 import api_router
from app.dependencies import get_current_user, get_db
from app.infrastructure.database import engine
from app.main import app
from app.modules.child.models import ChildChartVersion, ChildProfile
from tests.integration.test_child_api import PAYLOAD
from tests.integration.test_child_generation_lifecycle import _grant_direct_child_access, _seed_lifecycle

pytestmark = pytest.mark.asyncio

_NAME = "Synthetic Child R01"
_DOB = "2020-07-26"
_PLACE = "Synthetic Place R01"
_CONTEXT = "mostly_me"


@pytest.mark.usefixtures("_setup_database")
async def test_child_errors_are_uncacheable_and_unknown_field_names_are_redacted(
    db_session: AsyncSession, client: AsyncClient
) -> None:
    seed = await _seed_lifecycle(db_session)
    app.dependency_overrides[get_current_user] = lambda: seed.owner_id
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    absent = await client.get(f"/api/v1/child/children/{uuid4()}")
    assert absent.status_code == 404
    assert absent.headers.get("cache-control") == "private, no-store"
    body = {**PAYLOAD, "Private child DOB 2021-05-12": "private-value"}
    invalid = await client.post("/api/v1/child/children", headers={"Idempotency-Key": "private-errors"}, json=body)
    assert invalid.status_code == 422
    assert invalid.headers.get("cache-control") == "private, no-store"
    assert "Private child DOB" not in invalid.text
    assert "private-value" not in invalid.text


@asynccontextmanager
async def _write_failure_trigger(db_session: AsyncSession) -> AsyncIterator[None]:
    await db_session.execute(
        text("""
        CREATE FUNCTION child_privacy_probe_failure() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'Child row rejected: % % % %',
                NEW.display_name, NEW.birth_date, NEW.birth_place, NEW.caregiver_context;
        END
        $$
    """)
    )
    await db_session.execute(
        text("""
        CREATE CONSTRAINT TRIGGER child_privacy_probe
        AFTER INSERT ON child_profiles DEFERRABLE INITIALLY DEFERRED
        FOR EACH ROW EXECUTE FUNCTION child_privacy_probe_failure()
    """)
    )
    await db_session.commit()
    try:
        yield
    finally:
        await db_session.execute(text("DROP TRIGGER child_privacy_probe ON child_profiles"))
        await db_session.execute(text("DROP FUNCTION child_privacy_probe_failure()"))
        await db_session.commit()


def _failing_read(session: Session) -> None:
    # PostgreSQL puts the argument values in the original driver error, even
    # when SQLAlchemy hides bound parameters in its own diagnostics and logs.
    session.connection().execute(
        text(
            "SELECT CAST(concat(CAST(:name AS text), CAST(:dob AS text), "
            "CAST(:place AS text), CAST(:context AS text)) AS integer)"
        ),
        {"name": _NAME, "dob": _DOB, "place": _PLACE, "context": _CONTEXT},
    )


def _fail_child_read(state: ORMExecuteState) -> None:
    if state.bind_mapper is not None and state.bind_mapper.class_ is ChildProfile and state.is_select:
        _failing_read(state.session)


@pytest.mark.usefixtures("_setup_database")
@pytest.mark.parametrize("failure", ["write", "read", "dependency_commit"])
async def test_child_db_failure_is_redacted_and_rolled_back(
    failure: str,
    db_session: AsyncSession,
    client: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    seed = await _seed_lifecycle(db_session)
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    app.dependency_overrides[get_current_user] = lambda: seed.owner_id
    monkeypatch.setattr("app.modules.child.router.settings.CHILD_REPORT_ENABLED", True)
    # Retain the canonical dependency so the real rollback runs. Use an isolated
    # engine pointed at the test DB with the production bind-log privacy option.
    del app.dependency_overrides[get_db]
    assert isinstance(db_session.bind, AsyncEngine)
    test_engine = create_async_engine(
        db_session.bind.url, poolclass=NullPool, hide_parameters=engine.sync_engine.hide_parameters
    )
    sync_factory = sessionmaker()
    factory = async_sessionmaker(test_engine, expire_on_commit=False, sync_session_class=sync_factory)
    monkeypatch.setattr("app.dependencies.async_session_factory", factory)
    rollbacks: list[Session] = []
    event.listen(sync_factory, "after_rollback", rollbacks.append)
    if failure == "read":
        event.listen(sync_factory, "do_orm_execute", _fail_child_read)
    elif failure == "dependency_commit":
        event.listen(sync_factory, "before_commit", _failing_read)

    birth_place = PAYLOAD["birth_place"]
    assert isinstance(birth_place, dict)
    payload = {
        **PAYLOAD,
        "display_name": _NAME,
        "birth_date": _DOB,
        "birth_place": {**birth_place, "label": _PLACE},
    }
    before = (
        await db_session.scalar(select(func.count()).select_from(ChildProfile)),
        await db_session.scalar(select(func.count()).select_from(ChildChartVersion)),
    )
    await db_session.commit()
    failure_trigger = _write_failure_trigger(db_session) if failure == "write" else nullcontext()
    try:
        caplog.clear()
        capsys.readouterr()
        async with failure_trigger:
            with caplog.at_level("INFO", logger="sqlalchemy.engine"):
                # The default HTTPX transport raises app exceptions, as would
                # diagnostics outside the app; a 500 alone would not prove containment.
                if failure == "write":
                    response = await client.post(
                        "/api/v1/child/children", headers={"Idempotency-Key": "private-db-error"}, json=payload
                    )
                else:
                    response = await client.get("/api/v1/child/children")
        assert response.status_code == 500
        assert response.json() == {"detail": "Child database operation failed"}
        assert "no-store" in response.headers["cache-control"].split(", ")
        assert rollbacks
        captured = capsys.readouterr()
        assert "SQL parameters hidden" in caplog.text
        for marker in (_NAME, _DOB, _PLACE, _CONTEXT):
            assert all(marker not in output for output in (response.text, caplog.text, captured.out, captured.err))
        async with AsyncSession(test_engine) as verifier:
            assert (
                await verifier.scalar(select(func.count()).select_from(ChildProfile)),
                await verifier.scalar(select(func.count()).select_from(ChildChartVersion)),
            ) == before
    finally:
        await test_engine.dispose()


async def test_child_db_connection_failure_is_uncacheable(client: AsyncClient, monkeypatch: pytest.MonkeyPatch) -> None:
    app.dependency_overrides[get_current_user] = uuid4
    del app.dependency_overrides[get_db]
    await engine.dispose()
    real_connect = asyncpg.connect
    # Reserve a loopback port without listening. asyncpg gets a real connection
    # refusal through the canonical engine and cannot reach an ambient database.
    with socket.socket() as reserved:
        reserved.bind(("127.0.0.1", 0))
        host, port = reserved.getsockname()

        async def connect_to_reserved_port(*args: Any, **kwargs: Any) -> Any:
            return await real_connect(user="probe", host=host, port=port, database="probe")

        monkeypatch.setattr(asyncpg, "connect", connect_to_reserved_port)
        try:
            response = await client.get("/api/v1/child/children")
            assert response.status_code == 500
            assert response.json() == {"detail": "Child database operation failed"}
            assert response.headers["cache-control"] == "private, no-store"
        finally:
            await engine.dispose()


@pytest.fixture
async def mounted_child_reader(
    _setup_database: None, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> AsyncIterator[AsyncClient]:
    seed = await _seed_lifecycle(db_session)
    await _grant_direct_child_access(db_session, user_id=seed.owner_id)
    assert isinstance(db_session.bind, AsyncEngine)
    test_args, test_kwargs = engine.dialect.create_connect_args(db_session.bind.url)
    real_connect = asyncpg.connect

    async def connect_to_test_db(*args: Any, **kwargs: Any) -> Any:
        return await real_connect(*test_args, **test_kwargs)

    await engine.dispose()
    mounted = FastAPI()
    mounted.include_router(api_router, prefix="/api/v1")
    mounted.dependency_overrides[get_current_user] = lambda: seed.owner_id
    with monkeypatch.context() as patch:
        patch.setattr(asyncpg, "connect", connect_to_test_db)
        try:
            async with AsyncClient(transport=ASGITransport(app=mounted), base_url="http://test") as client:
                yield client
        finally:
            await engine.dispose()


@pytest.mark.usefixtures("_setup_database")
async def test_child_read_disconnect_redacts_pool_diagnostics(
    mounted_child_reader: AsyncClient,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
    capsys: pytest.CaptureFixture[str],
) -> None:
    marker = "synthetic-child-pool-disconnect-probe"
    real_prepare = asyncpg.Connection.prepare
    disconnects = 0

    async def disconnect_on_child_select(connection: Any, query: str, *args: Any, **kwargs: Any) -> Any:
        nonlocal disconnects
        if not disconnects and "FROM child_profiles" in query:
            disconnects += 1
            connection.terminate()
            raise asyncpg.ConnectionDoesNotExistError(marker)
        return await real_prepare(connection, query, *args, **kwargs)

    monkeypatch.setattr(asyncpg.Connection, "prepare", disconnect_on_child_select)
    caplog.clear()
    capsys.readouterr()
    with caplog.at_level("INFO", logger="sqlalchemy.pool"):
        response = await mounted_child_reader.get("/api/v1/child/children")
    assert disconnects == 1
    assert response.status_code == 500
    assert response.json() == {"detail": "Child database operation failed"}
    assert response.headers["cache-control"] == "private, no-store"
    assert "Invalidate connection" in caplog.text
    captured = capsys.readouterr()
    assert all(marker not in output for output in (caplog.text, captured.out, captured.err))
    # The failed connection must still be invalidated and replaced.
    assert (await mounted_child_reader.get("/api/v1/child/children")).status_code == 200


@pytest.mark.usefixtures("_setup_database")
async def test_child_read_does_not_log_result_rows_at_sqlalchemy_debug(
    mounted_child_reader: AsyncClient, caplog: pytest.LogCaptureFixture, capsys: pytest.CaptureFixture[str]
) -> None:
    marker = "Ребёнок"  # Synthetic display name from the lifecycle seed.
    caplog.clear()
    capsys.readouterr()
    with caplog.at_level("DEBUG", logger="sqlalchemy.engine"):
        response = await mounted_child_reader.get("/api/v1/child/children")
    assert response.status_code == 200
    assert response.json()["children"][0]["display_name"] == marker
    assert "FROM child_profiles" in caplog.text
    assert "SQL parameters hidden" in caplog.text
    captured = capsys.readouterr()
    assert all(marker not in output for output in (caplog.text, captured.out, captured.err))


@pytest.mark.parametrize("error", [OSError(errno.EIO, "file probe"), TimeoutError("non-database probe")])
async def test_child_does_not_label_non_database_os_errors_as_database_failures(
    client: AsyncClient, error: OSError
) -> None:
    async def fail_before_database() -> None:
        raise error

    app.dependency_overrides[get_current_user] = fail_before_database
    with pytest.raises(OSError) as exc_info:
        await client.get("/api/v1/child/children")
    assert exc_info.value is error


async def test_child_unreachable_database_is_redacted_before_span_export(
    monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    marker = "synthetic-child-enetunreach-probe"
    attempts = 0

    async def unreachable_connect(*args: Any, **kwargs: Any) -> None:
        nonlocal attempts
        attempts += 1
        raise OSError(errno.ENETUNREACH, marker)

    assert type(OSError(errno.ENETUNREACH, marker)) is OSError
    # Keep the canonical dependency and engine. Inject only the asyncpg
    # network failure, before any real connection or SQL is possible.
    await engine.dispose()
    monkeypatch.setattr(asyncpg, "connect", unreachable_connect)
    mounted = FastAPI()
    mounted.include_router(api_router, prefix="/api/v1")
    mounted.dependency_overrides[get_current_user] = uuid4
    exporter = InMemorySpanExporter()
    provider = TracerProvider()
    provider.add_span_processor(SimpleSpanProcessor(exporter))
    FastAPIInstrumentor.instrument_app(mounted, tracer_provider=provider)
    try:
        # Inspect the fallback HTTP response and exported diagnostics together
        # if the failure accidentally escapes the route again.
        async with AsyncClient(
            transport=ASGITransport(app=mounted, raise_app_exceptions=False), base_url="http://test"
        ) as client:
            response = await client.get("/api/v1/child/children")
        spans = exporter.get_finished_spans()
        assert attempts == 1
        assert any(span.attributes and span.attributes.get("http.status_code") == 500 for span in spans)
        exported = "\n".join(span.to_json() for span in spans)
        assert (response.status_code, response.headers.get("cache-control"), marker in exported) == (
            500,
            "private, no-store",
            False,
        )
        assert response.json() == {"detail": "Child database operation failed"}
        assert marker not in caplog.text
    finally:
        provider.shutdown()
        await engine.dispose()
