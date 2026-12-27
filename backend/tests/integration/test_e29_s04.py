"""E29 storage: scoped synthetic rows only."""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
from collections.abc import AsyncIterator, Iterator
from datetime import UTC, date, datetime
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from sqlalchemy import delete, func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from app.config import settings
from app.modules.astrotype_v2 import models as m
from app.modules.astrotype_v2.repository import AstrotypeV2Repository
from app.modules.profiles.models import PersonProfile
from app.modules.profiles.service import ProfileService
from app.modules.users.models import User


@pytest.fixture(autouse=True)
def _enable_candidate_writes(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)


async def owner(db: AsyncSession) -> tuple[UUID, UUID]:
    user = User(
        id=uuid4(),
        email=f"{uuid4()}@example.invalid",
        hashed_password=uuid4().hex,
        name="Synthetic",
        account_tier="plus",
    )
    db.add(user)
    await db.flush()
    profile = PersonProfile(
        id=uuid4(),
        user_id=user.id,
        name="Synthetic",
        birth_date=date(2000, 1, 1),
        birth_place="Test",
        latitude=50.0,
        longitude=10.0,
        timezone="UTC",
    )
    db.add(profile)
    await db.flush()
    return user.id, profile.id


def snapshot(pair: tuple[UUID, UUID]) -> m.SelfSnapshotV3:
    return m.SelfSnapshotV3(
        id=uuid4(),
        user_id=pair[0],
        profile_id=pair[1],
        source_revision=str(uuid4()),
        engine_version="fixture",
        rules_version="self_signals_v1",
        chart={"zone": "UTC"},
        facts={"Moon.sign": "Leo"},
        limitations=["Moon.house"],
    )


def edition(source: m.SelfSnapshotV3, version: int = 1) -> m.SelfEditionV3:
    return m.SelfEditionV3.from_snapshot(
        source,
        user_id=source.user_id,
        profile_id=source.profile_id,
        version=version,
        request_id=uuid4(),
        plan_version="plan-v1",
        plan=["core", "mind"],
    )


async def test_e29_04_01_identity(edition_db: AsyncSession) -> None:
    db = edition_db
    one, two = await owner(db), await owner(db)
    first, second, foreign = snapshot(one), snapshot(one), snapshot(two)
    db.add_all([first, second, foreign])
    await db.flush()
    a, b = edition(first), edition(second, 2)
    assert a.id and b.id and a.id != b.id and a.snapshot_id != b.snapshot_id
    db.add_all([a, b])
    await db.flush()
    with pytest.raises(ValueError, match="snapshot_owner"):
        m.SelfEditionV3.from_snapshot(
            foreign, user_id=one[0], profile_id=one[1], version=3, request_id=uuid4(), plan_version="v1", plan=["core"]
        )
    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            forged = edition(first, 3)
            forged.snapshot_id = foreign.id
            db.add(forged)
            await db.flush()
    with pytest.raises(IntegrityError):
        async with db.begin_nested():
            db.add(snapshot((two[0], one[1])))
            await db.flush()


def attempt(e: m.SelfEditionV3, number: int) -> m.SelfAttemptV3:
    return m.SelfAttemptV3(
        id=uuid4(),
        edition_id=e.id,
        user_id=e.user_id,
        profile_id=e.profile_id,
        stage="chapter",
        chapter_key="core",
        number=number,
        status="succeeded",
    )


def chapter(a: m.SelfAttemptV3) -> m.SelfChapterV3:
    return m.SelfChapterV3(
        id=uuid4(),
        edition_id=a.edition_id,
        profile_id=a.profile_id,
        user_id=a.user_id,
        attempt_id=a.id,
        chapter_key=a.chapter_key,
        stage="chapter",
        body="Synthetic",
        provenance={"prompt": "fixture"},
    )


async def test_e29_04_02_attempts(edition_db: AsyncSession) -> None:
    db = edition_db
    source = snapshot(await owner(db))
    db.add(source)
    await db.flush()
    e = edition(source)
    db.add(e)
    await db.flush()
    first, second = attempt(e, 1), attempt(e, 2)
    db.add_all([first, second])
    await db.flush()
    db.add(chapter(first))
    await db.flush()
    foreign = attempt(e, 3)
    foreign.user_id = uuid4()
    swapped = chapter(second)
    swapped.chapter_key = "mind"
    for invalid in (attempt(e, 1), chapter(second), foreign, swapped):
        with pytest.raises(IntegrityError):
            async with db.begin_nested():
                db.add(invalid)
                await db.flush()


BASE = "e27s080001"
HEAD = "e29s040001"
TABLES = {"self_v3_" + k for k in ("snapshots", "editions", "attempts", "chapters", "publications", "active")}


def command(env: dict[str, str], *args: str, fail: bool = False) -> str:
    result = subprocess.run(args, env=env, capture_output=True, text=True, timeout=120, check=False)  # noqa: S603
    assert (result.returncode != 0) == fail, result.stderr[-1600:]
    return result.stdout + result.stderr


@pytest.fixture(scope="module")
def private_pg() -> Iterator[dict[str, str]]:
    # Never adopt a database from application settings, even when running locally.
    pg = shutil.which("pg_config")
    bindir = Path(command(dict(os.environ), pg, "--bindir").strip()) if pg else None
    if not bindir or not (bindir / "initdb").is_file() or getattr(os, "geteuid", lambda: 0)() == 0:
        if os.environ.get("E29_REQUIRE_PG"):
            pytest.fail("PostgreSQL server binaries and non-root required")
        pytest.skip("Run E29 rehearsal with PostgreSQL server tools as a non-root user")
    with tempfile.TemporaryDirectory(prefix="e29-") as work:
        env = {k: v for k, v in os.environ.items() if not k.startswith("PG")}
        env.update(PATH=f"{bindir}:{env['PATH']}", PGUSER="e29", PGHOST=work, PGPORT="5432")
        data = work + "/pg"
        command(env, "initdb", "-D", data, "-A", "trust", "-U", "e29", "--encoding=UTF8", "--locale=C", "--no-sync")
        command(env, "pg_ctl", "-D", data, "-l", work + "/pg.log", "-o", f"-F -h '' -k '{work}'", "-w", "start")
        try:
            yield env
        finally:
            command(env, "pg_ctl", "-D", data, "-m", "fast", "-w", "stop")


def fresh(pg: dict[str, str], name: str) -> dict[str, str]:
    command(pg, "createdb", name)
    env = {**pg, "PGDATABASE": name, "DATABASE_URL": f"postgresql+asyncpg://e29@/{name}?host={pg['PGHOST']}"}
    query = (
        "SELECT current_database(),inet_server_addr(),current_schemas(false),count(*) "
        "FROM pg_tables WHERE schemaname='public'"
    )
    assert command(env, "psql", "-XAtc", query).strip() == name + "||{public}|0"
    return env


def migrate(env: dict[str, str], target: str = HEAD, *, down: bool = False, fail: bool = False) -> str:
    return command(env, sys.executable, "-m", "alembic", "downgrade" if down else "upgrade", target, fail=fail)


@pytest.fixture(scope="module")
def edition_template(private_pg: dict[str, str]) -> dict[str, str]:
    env = fresh(private_pg, "edition_template")
    migrate(env)
    return private_pg


@pytest.fixture
async def edition_db(edition_template: dict[str, str]) -> AsyncIterator[AsyncSession]:
    name = "edition_" + uuid4().hex
    command(edition_template, "createdb", "-T", "edition_template", name)
    engine = create_async_engine(f"postgresql+asyncpg://e29@/{name}?host={edition_template['PGHOST']}")
    try:
        async with AsyncSession(engine) as db:
            identity = await db.execute(
                text("SELECT current_database(),inet_server_addr(),version_num FROM alembic_version")
            )
            assert identity.one() == (name, None, HEAD)
            yield db
    finally:
        await engine.dispose()


async def legacy(db: AsyncSession, pair: tuple[UUID, UUID], active: bool) -> UUID:
    chart = m.NatalChart(
        id=uuid4(),
        user_id=pair[0],
        profile_id=pair[1],
        engine_version="fixture",
        input_hash=uuid4().hex,
        birth_datetime_utc=datetime(2000, 1, 1, tzinfo=UTC),
        timezone="UTC",
        latitude=50.0,
        longitude=10.0,
    )
    db.add(chart)
    await db.flush()
    report = m.NatalReport(
        id=uuid4(),
        chart_id=chart.id,
        status="complete",
        version=1,
        narrative_payload={"sections": [{"body": "original"}]},
    )
    db.add(report)
    await db.flush()
    if active:
        await AstrotypeV2Repository(db).activate_report(profile_id=pair[1], user_id=pair[0], report_id=report.id)
    return report.id


async def inventory(db: AsyncSession) -> dict[str, tuple[int, str]]:
    tables = await db.scalars(
        text("SELECT tablename FROM pg_tables WHERE schemaname='public' AND tablename!='alembic_version'")
    )
    result = {}
    for table in set(tables) - TABLES:
        assert table.replace("_", "").isalnum()
        sql = f"""SELECT count(*), md5(coalesce(string_agg(t::text, chr(10) ORDER BY t::text), '')) FROM "{table}" t"""  # noqa: S608
        count, digest = (await db.execute(text(sql))).one()
        result[table] = (count, digest)
    return result


async def constraints(db: AsyncSession) -> set[tuple[str, str, str]]:
    result = await db.execute(
        text("""
        SELECT t.relname, c.conname, pg_get_constraintdef(c.oid)
        FROM pg_constraint c JOIN pg_class t ON t.oid=c.conrelid
        WHERE t.relnamespace='public'::regnamespace
    """)
    )
    return {(table, name, definition) for table, name, definition in result if table not in TABLES}


async def verify_schema(env: dict[str, str], expected: str) -> None:
    engine = create_async_engine(env["DATABASE_URL"])
    async with AsyncSession(engine) as db:
        assert await db.scalar(text("SELECT version_num FROM alembic_version")) == expected
        names = await db.scalars(text("SELECT tablename FROM pg_tables WHERE schemaname='public'"))
        assert set(names) & TABLES == (TABLES if expected == HEAD else set())
    await engine.dispose()


async def test_e29_04_03_upgrade(private_pg: dict[str, str]) -> None:
    clean = fresh(private_pg, "clean")
    migrate(clean)
    await verify_schema(clean, HEAD)
    old = fresh(private_pg, "old")
    migrate(old, BASE)
    engine = create_async_engine(old["DATABASE_URL"])
    async with AsyncSession(engine) as db:
        uid, pid = await owner(db)
        rid = await legacy(db, (uid, pid), True)
        await db.commit()
        before = await inventory(db)
        original_constraints = await constraints(db)
        assert any(table == "person_profiles" for table, _, _ in original_constraints)
    await engine.dispose()
    dump = old["PGHOST"] + "/old.dump"
    command(old, "pg_dump", "-Fc", "-f", dump, "old")
    restored = fresh(private_pg, "restored")
    command(restored, "pg_restore", "-e", "-d", "restored", dump)
    restored_constraints: set[tuple[str, str, str]] = set()
    for rev in (BASE, HEAD):
        if rev == HEAD:
            migrate(restored)
        await verify_schema(restored, rev)
        engine = create_async_engine(restored["DATABASE_URL"])
        async with AsyncSession(engine) as db:
            assert await inventory(db) == before
            if rev == BASE:
                # pg_restore can reparse CHECK expressions with explicit casts. Compare
                # exact definitions across the migration on the same restored cluster.
                restored_constraints = await constraints(db)
                assert {c[:2] for c in restored_constraints} == {c[:2] for c in original_constraints}
            else:
                assert await constraints(db) == restored_constraints
            user = await db.get(User, uid)
            assert user and user.account_tier == "plus"
            report = await AstrotypeV2Repository(db).get_latest_report_for_profile(user_id=uid, profile_id=pid)
            assert report and report.id == rid and report.narrative_payload["sections"][0]["body"] == "original"
        await engine.dispose()


async def test_e29_04_04_guard(private_pg: dict[str, str]) -> None:
    empty = fresh(private_pg, "empty")
    migrate(empty)
    migrate(empty, BASE, down=True)
    await verify_schema(empty, BASE)
    migrate(empty)
    await verify_schema(empty, HEAD)
    full = fresh(private_pg, "full")
    migrate(full)
    engine = create_async_engine(full["DATABASE_URL"])
    async with AsyncSession(engine, expire_on_commit=False) as db:
        row = snapshot(await owner(db))
        db.add(row)
        await db.commit()
    error = migrate(full, BASE, down=True, fail=True)
    assert "Refusing lossy downgrade: Self V3" in error
    await verify_schema(full, HEAD)
    async with AsyncSession(engine) as db:
        saved = await db.get(m.SelfSnapshotV3, row.id)
        assert saved and saved.facts == row.facts and saved.limitations == row.limitations
    await engine.dispose()


@pytest.mark.parametrize("mode", ["no_report", "fallback", "active"])
async def test_e29_04_05_parallel(edition_db: AsyncSession, mode: str) -> None:
    sessions = async_sessionmaker(edition_db.bind, expire_on_commit=False)
    async with sessions() as writer:
        pair = await owner(writer)
        uid, pid = pair
        old = None if mode == "no_report" else await legacy(writer, pair, mode == "active")
        if old is not None:
            chart_id = await writer.scalar(select(m.NatalReport.chart_id).where(m.NatalReport.id == old))
            writer.add(m.NatalReport(id=uuid4(), chart_id=chart_id, status="narrative_failed", version=2))
        source = snapshot(pair)
        writer.add(source)
        await writer.commit()
    request = uuid4()
    barrier = asyncio.Barrier(2)

    async def create() -> UUID:
        async with sessions() as session:
            await barrier.wait()
            result = await AstrotypeV2Repository(session).create_self_candidate(
                user_id=uid,
                profile_id=pid,
                snapshot_id=source.id,
                request_id=request,
                plan_version="v1",
                plan=["core", "mind"],
            )
            await session.commit()
            return result

    first, second = await asyncio.wait_for(asyncio.gather(create(), create()), timeout=15)
    assert first == second
    async with sessions() as session:
        e = await session.get(m.SelfEditionV3, first)
        assert e and e.version == 1
        assert await session.scalar(select(func.count()).select_from(m.SelfEditionV3)) == 1
        failed = attempt(e, 1)
        failed.status = "failed"
        session.add(failed)
        await session.commit()
    async with sessions() as reader:
        repo = AstrotypeV2Repository(reader)
        report = await repo.get_latest_report_for_profile(user_id=uid, profile_id=pid)
        assert (report.id if report else None) == old
        assert await repo.get_self_publication(user_id=uid, profile_id=pid) == old
        with pytest.raises(ValueError, match="request_conflict"):
            await repo.create_self_candidate(
                user_id=uid, profile_id=pid, snapshot_id=source.id, request_id=request, plan_version="v2", plan=["core"]
            )
        with pytest.raises(ValueError, match="owner"):
            await repo.create_self_candidate(
                user_id=uuid4(),
                profile_id=pid,
                snapshot_id=source.id,
                request_id=request,
                plan_version="v1",
                plan=["core", "mind"],
            )


async def test_e29_04_05_concurrent_snapshots(edition_db: AsyncSession) -> None:
    sessions = async_sessionmaker(edition_db.bind, expire_on_commit=False)
    pair = await owner(edition_db)
    await edition_db.commit()
    barrier = asyncio.Barrier(2)

    async def create() -> UUID:
        async with sessions() as db:
            source = snapshot(pair)
            db.add(source)
            await db.flush()
            await barrier.wait()
            rid = await AstrotypeV2Repository(db).create_self_candidate(
                user_id=pair[0],
                profile_id=pair[1],
                snapshot_id=source.id,
                request_id=uuid4(),
                plan_version="v1",
                plan=["core"],
            )
            await db.commit()
            return rid

    ids = await asyncio.wait_for(asyncio.gather(create(), create()), timeout=20)
    assert len(set(ids)) == 2
    versions = await edition_db.scalars(select(m.SelfEditionV3.version).where(m.SelfEditionV3.id.in_(ids)))
    assert sorted(versions) == [1, 2]


async def test_e29_04_06_snapshot(private_pg: dict[str, str], monkeypatch: pytest.MonkeyPatch) -> None:
    from app.modules.astrotype_v2 import synthesis

    env = fresh(private_pg, "frozen")
    migrate(env)
    engine = create_async_engine(env["DATABASE_URL"])
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        uid, pid = await owner(db)
        source = snapshot((uid, pid))
        db.add(source)
        await db.flush()
        plan = ["mind", "core"]
        rid = await AstrotypeV2Repository(db).create_self_candidate(
            user_id=uid, profile_id=pid, snapshot_id=source.id, request_id=uuid4(), plan_version="v1", plan=plan
        )
        await db.commit()
    plan.reverse()
    monkeypatch.setattr(synthesis, "DEFAULT_ORBS", {})
    async with sessions() as db:
        repo = AstrotypeV2Repository(db)
        saved = await repo.load_self_edition(user_id=uid, profile_id=pid, edition_id=rid)
        assert saved and saved.plan == ("mind", "core") and saved.plan_version == "v1"
        assert saved.narrative_version == "self_v3" and saved.version == 1
        assert saved.rules_version == "self_signals_v1" and saved.engine_version == "fixture"
        assert saved.snapshot_id == source.id and saved.source_revision == source.source_revision
        assert saved.facts == source.facts and saved.chart == source.chart and saved.limitations == ("Moon.house",)
        assert await repo.load_self_edition(user_id=uuid4(), profile_id=pid, edition_id=rid) is None
        assert await repo.load_self_edition(user_id=uid, profile_id=uuid4(), edition_id=rid) is None
        for sql in (
            "UPDATE self_v3_snapshots SET facts='{}'",
            "UPDATE self_v3_editions SET plan='[1]'",
            "DELETE FROM self_v3_snapshots",
        ):
            with pytest.raises(IntegrityError, match="immutable_self_v3_history"):
                async with db.begin_nested():
                    await db.execute(text(sql))
        assert await repo.load_self_edition(user_id=uid, profile_id=pid, edition_id=rid) == saved
    await engine.dispose()


async def populate(db: AsyncSession) -> tuple[m.SelfEditionV3, m.SelfAttemptV3]:
    source = snapshot(await owner(db))
    db.add(source)
    await db.flush()
    e = edition(source)
    db.add(e)
    await db.flush()
    first = attempt(e, 1)
    db.add(first)
    await db.flush()
    db.add(chapter(first))
    db.add(
        m.SelfPublicationV3(
            id=uuid4(), edition_id=e.id, user_id=e.user_id, profile_id=e.profile_id, result={"body": "Synthetic"}
        )
    )
    await db.flush()
    db.add(m.SelfActiveV3(id=uuid4(), edition_id=e.id, user_id=e.user_id, profile_id=e.profile_id))
    await db.flush()
    return e, first


async def rows_for(db: AsyncSession, uid: UUID) -> dict[str, str | None]:
    result = {}
    for table in sorted(TABLES):
        query = f"SELECT string_agg(t::text,chr(10) ORDER BY t::text) FROM {table} t WHERE user_id=:uid"  # noqa: S608
        result[table] = await db.scalar(text(query), {"uid": uid})
    return result


@pytest.mark.parametrize("mode", ["profile", "direct_sql_cascade_only"])
async def test_e29_04_07_purge(private_pg: dict[str, str], mode: str) -> None:
    """Direct SQL is a cascade check, NOT the missing product account-erasure flow."""
    env = fresh(private_pg, mode)
    migrate(env)
    engine = create_async_engine(env["DATABASE_URL"])
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    async with sessions() as db:
        a, prior = await populate(db)
        other, _ = await populate(db)
        await db.commit()
        original = await rows_for(db, other.user_id)
        assert all(original.values()) and all((await rows_for(db, a.user_id)).values())
        repo = AstrotypeV2Repository(db)
        assert await repo.get_self_publication(user_id=a.user_id, profile_id=a.profile_id) == a.id
        assert await repo.get_self_publication(user_id=other.user_id, profile_id=a.profile_id) is None
    async with sessions() as db:
        if mode == "profile":
            await ProfileService(db).delete(profile_id=a.profile_id, user_id=a.user_id)
        else:
            await db.execute(delete(User).where(User.id == a.user_id))
        await db.commit()
    async with sessions() as db:
        assert (await db.get(User, a.user_id) is not None) == (mode == "profile")
        assert await db.get(PersonProfile, a.profile_id) is None
        for stale in (attempt(a, 2), chapter(prior)):
            with pytest.raises(IntegrityError):
                async with db.begin_nested():
                    db.add(stale)
                    await db.flush()
        with pytest.raises(ValueError, match="owner"):
            await AstrotypeV2Repository(db).create_self_candidate(
                user_id=a.user_id,
                profile_id=a.profile_id,
                snapshot_id=a.snapshot_id,
                request_id=a.request_id,
                plan_version=a.plan_version,
                plan=a.plan,
            )
        await db.commit()
    async with sessions() as db:
        assert not any((await rows_for(db, a.user_id)).values())
        assert await rows_for(db, other.user_id) == original
    await engine.dispose()
