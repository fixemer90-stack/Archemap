"""Exercise the guarded migration on a disposable restored PostgreSQL database."""

import asyncio
import os
import subprocess
import sys
from pathlib import Path

import pytest
from sqlalchemy import delete, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.tarot.models import TarotContext
from app.modules.users.models import User
from tests.integration.test_tarot_storage import _context, _owner, _profile

pytest_plugins = ("tests.integration.test_tarot_storage",)

BASE = "e22r050001"
HEAD = "e27s080001"
TAROT = {"tarot_readings", "tarot_attempts", "tarot_requests", "tarot_journal", "tarot_contexts"}
BACKEND = Path(__file__).resolve().parents[2]


def _alembic(*args: str, ok: bool = True) -> str:
    env = {**os.environ, "DATABASE_URL": os.environ["E27_STORAGE_TEST_URL"]}
    result = subprocess.run(  # noqa: S603 - fixed CLI, disposable URL validated by fixture
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND,
        env=env,
        capture_output=True,
        text=True,
        timeout=100,
        check=False,
    )
    assert (result.returncode == 0) is ok, result.stderr
    return result.stdout + result.stderr


async def _tables(s: AsyncSession) -> set[str]:
    return set(
        (
            await s.scalars(
                text("SELECT tablename FROM pg_tables WHERE schemaname = 'public' AND tablename LIKE 'tarot_%'")
            )
        ).all()
    )


async def test_guarded_downgrade_and_empty_roundtrip(tarot_session: AsyncSession) -> None:
    s = tarot_session
    if not os.environ.get("E27_MIGRATION_REHEARSAL"):
        pytest.skip("This test requires the dedicated restored synthetic database")
    assert await s.scalar(text("SELECT current_database()")) == "e27_restore"
    assert await _tables(s) == TAROT
    owner = await _owner(s)
    profile = await _profile(s, owner)
    s.add(_context(owner, profile))
    await s.commit()
    error = await asyncio.to_thread(_alembic, "downgrade", BASE, ok=False)
    assert "Refusing lossy downgrade: E27 storage is not empty" in error
    assert await _tables(s) == TAROT
    assert await s.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
    assert await s.get(TarotContext, (owner, profile)) is not None
    await s.execute(delete(User).where(User.id == owner))
    await s.commit()
    await asyncio.to_thread(_alembic, "downgrade", BASE)
    assert not await _tables(s)
    assert await s.scalar(text("SELECT version_num FROM alembic_version")) == BASE
    await s.rollback()
    await asyncio.to_thread(_alembic, "upgrade", HEAD)
    assert await _tables(s) == TAROT
    assert await s.scalar(text("SELECT version_num FROM alembic_version")) == HEAD
    fk = (
        await s.execute(
            text(
                "SELECT condeferrable, condeferred FROM pg_constraint "
                "WHERE conname = 'fk_tarot_readings_active_attempt'"
            )
        )
    ).one()
    assert fk == (True, True)
