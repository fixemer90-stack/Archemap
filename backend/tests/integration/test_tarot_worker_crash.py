"""Exercise the durable send fence across real Celery prefork child loss."""

# Cross-process file and log barriers cannot use an asyncio.Event.
# ruff: noqa: ASYNC110
import asyncio
import os
import signal
import sys
from datetime import datetime, timedelta
from pathlib import Path
from uuid import UUID, uuid4

import pytest
from celery import Celery
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.config import settings
from app.modules.tarot import repository, service
from app.modules.tarot.models import TarotAttempt, TarotJournal, TarotReading
from app.modules.tarot.retry import retry_reading
from app.modules.tarot.schemas import Create
from tests.integration.test_tarot_api import _verified
from tests.integration.test_tarot_storage import _owner, _profile
from tests.unit.test_tarot_guidebook_runtime import _build

pytest_plugins = ("tests.integration.test_tarot_storage",)


@pytest.mark.parametrize("phase", ["before", "marked", "validated", "rollback", "late"])
async def test_prefork_recovery(
    phase: str, tarot_session: AsyncSession, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    assert os.environ["E27_STORAGE_TEST_URL"] == settings.DATABASE_URL
    assert settings.REDIS_URL.startswith("unix://") and "/e27-" in settings.REDIS_URL
    socket = settings.REDIS_URL.removeprefix("unix://").split("?", 1)[0]
    broker = f"redis+socket://{socket}?virtual_host=2"
    digest, _ = _build(tmp_path, "synthetic")
    monkeypatch.setenv("TAROT_GUIDEBOOK_RESOURCE_ROOT", str(tmp_path))
    env = {
        **os.environ,
        "CELERY_BROKER_URL": broker,
        "CELERY_RESULT_BACKEND": "cache+memory://",
        "E27_SMOKE_PHASE": phase,
    }
    for key, value in {
        "TAROT_ENABLED": True,
        "TAROT_GENERATION_ENABLED": True,
        "LLM_ENABLED": True,
        "LLM_PROVIDER": "deepseek",
        "LLM_API_KEY": "synthetic-not-used",
        "LLM_MODEL": "fixture-model",
        "TAROT_GUIDEBOOK_RESOURCE_SHA256": digest,
    }.items():
        monkeypatch.setattr(settings, key, value)
        env[key] = str(value)
    db = tarot_session
    assert db.bind is not None
    sessions = async_sessionmaker(db.bind, expire_on_commit=False)
    owner = await _owner(db)
    await _verified(db, owner)
    await _profile(db, owner)
    await db.commit()
    (reading, journal, attempt), created = await service.admit(
        db, owner, uuid4(), Create(question="private-question-s10-7f6d", spread="single")
    )
    assert created
    await db.commit()
    processes: list[asyncio.subprocess.Process] = []
    log = tmp_path / "worker.log"
    counter = tmp_path / "http.count"
    sender = Celery("probe", broker=broker, backend="cache+memory://")

    async def start(role: str) -> None:
        with (tmp_path / f"{role}.log").open("wb") as output:
            processes.append(
                await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-m",
                    "tests.integration.tarot_celery_smoke",
                    role,
                    str(tmp_path),
                    env=env,
                    stdout=output,
                    stderr=output,
                    start_new_session=True,
                )
            )

    def sends() -> list[str]:
        return counter.read_text().splitlines() if counter.exists() else []

    async def wait_state(id_: UUID, state: str) -> TarotAttempt:
        while True:
            assert all(p.returncode is None for p in processes)
            async with sessions() as reader:
                row = await reader.get(TarotAttempt, id_)
                assert row is not None
                if row.state == state:
                    return row
                assert row.state not in {"ready", "failed"}
            await asyncio.sleep(0.1)

    async def duplicate() -> None:
        task = sender.send_task("tarot.interpret", args=[str(attempt.id)], ignore_result=True)
        while f"tarot.interpret[{task.id}] succeeded" not in log.read_text():
            await asyncio.sleep(0.1)

    try:
        async with asyncio.timeout(60):
            await start("worker")
            sender.send_task("tarot.interpret", args=[str(attempt.id)], ignore_result=True)
            if phase == "late":
                while not sends():
                    await asyncio.sleep(0.1)
            elif phase == "rollback":
                while "tarot_interpret_interrupted" not in log.read_text():
                    await asyncio.sleep(0.1)
                assert (tmp_path / phase).exists()
            else:
                while not (tmp_path / phase).exists() or "SIGKILL" not in log.read_text():
                    await asyncio.sleep(0.1)
            original = await wait_state(attempt.id, "running")
            assert original.lease_token is not None
            assert (original.dispatch_at is None) == (phase == "before")
            await duplicate()
            initial = ["send"] if phase in {"validated", "rollback", "late"} else []
            assert sends() == initial
            # Accelerate only the deadline, never synthesize a claim or send marker.
            async with sessions.begin() as writer:
                current = await writer.get(TarotAttempt, attempt.id)
                assert current is not None and current.lease_token == original.lease_token
                current.lease_until = await repository.clock(writer)
            await start("beat")
            recovered = await wait_state(attempt.id, "ready" if phase == "before" else "failed")
            assert "Scheduler: Sending due task" in (tmp_path / "beat.log").read_text()
            if phase == "before":
                assert recovered.lease_token != original.lease_token
            else:
                assert recovered.error_code == "outcome_unknown" and recovered.dispatch_at == original.dispatch_at
                await duplicate()
                assert sends() == initial
            if phase == "late":
                clock = repository.clock

                async def later(session: AsyncSession) -> datetime:
                    return await clock(session) + timedelta(seconds=31)

                with monkeypatch.context() as m:
                    m.setattr(repository, "clock", later)
                    async with sessions.begin() as writer:
                        (_, _, successor), created = await retry_reading(writer, owner, reading.id, uuid4(), 1)
                        assert created and successor.no == 2
                sender.send_task("tarot.interpret", args=[str(successor.id)], ignore_result=True)
                await wait_state(successor.id, "ready")
                (tmp_path / "release").touch()
                while not (tmp_path / "late-result").exists():
                    await asyncio.sleep(0.1)
                assert (tmp_path / "late-result").read_text() == "False"
            await duplicate()
            async with sessions() as reader:
                final = await reader.get(TarotReading, reading.id)
                rows = list(
                    await reader.scalars(
                        select(TarotAttempt).where(TarotAttempt.reading_id == reading.id).order_by(TarotAttempt.no)
                    )
                )
                assert final is not None and final.active_no == len(rows) == (2 if phase == "late" else 1)
                assert final.cards == reading.cards and final.question == reading.question
                saved_journal = await reader.get(TarotJournal, reading.id)
                assert saved_journal is not None and saved_journal.revision == journal.revision
                ready = phase in {"before", "late"}
                assert final.state == rows[-1].state == ("ready" if ready else "failed")
                assert final.body == ("Celery fixture" if ready else None)
                if phase != "before":
                    assert rows[0].error_code == "outcome_unknown" and rows[0].dispatch_at == original.dispatch_at
                assert sends() == initial + (["send"] if ready else [])
            for output in (log, tmp_path / "beat.log"):
                content = output.read_text(errors="replace")
                assert "private-question-s10-7f6d" not in content
                assert "private-snapshot-s10-913c" not in content
                assert not any(f'"{key}":' in content for key in reading.natal)
    except TimeoutError:
        pytest.fail(log.read_text(errors="replace")[-3000:])
    finally:
        (tmp_path / "release").touch()
        sender.close()
        for process in reversed(processes):
            if process.returncode is None:
                process.terminate()
            try:
                await asyncio.wait_for(process.wait(), 8)
            except TimeoutError:
                os.killpg(process.pid, signal.SIGKILL)
                await process.wait()
