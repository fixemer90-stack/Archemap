"""Subprocess entry points for the socket-only Tarot queue smoke."""

# Cross-process file and log barriers cannot use an asyncio.Event.
# ruff: noqa: ASYNC110
import asyncio
import json
import os
import signal
import sys
from pathlib import Path
from unittest.mock import patch

import httpx
import respx
from sqlalchemy import event
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm import Session

from app.modules.tarot import worker
from app.modules.tarot.models import TarotReading
from workers.celery_app import app


def _interrupt(path: Path, phase: str) -> None:
    # Only the first prefork child reaching this boundary dies.
    try:
        (path / phase).touch(exist_ok=False)
    except FileExistsError:
        return
    os.kill(os.getpid(), signal.SIGKILL)


def _install_fault(path: Path, phase: str) -> None:
    if phase == "rollback":
        # Fail after the UPDATE reaches PostgreSQL but before the result commits.
        def fail_publication(session: Session, _flush_context: object) -> None:
            if any(isinstance(row, TarotReading) and row.state == "ready" for row in session.dirty):
                (path / phase).touch()
                raise SQLAlchemyError("private-snapshot-s10-913c")

        event.listen(Session, "after_flush", fail_publication)

    mark = worker.mark_dispatch
    settle = worker.settle

    async def dispatch(sessions: async_sessionmaker[AsyncSession], lease: worker.Lease) -> bool:
        if phase == "before":
            _interrupt(path, phase)
        marked = await mark(sessions, lease)
        if marked and phase == "marked":
            _interrupt(path, phase)
        return marked

    async def publish(
        sessions: async_sessionmaker[AsyncSession],
        lease: worker.Lease,
        *,
        body: str | None = None,
        failure: worker.Failure | None = None,
        usage: dict[str, int] | None = None,
    ) -> bool:
        if phase == "validated" and body == "Celery fixture":
            _interrupt(path, phase)
        accepted = await settle(sessions, lease, body=body, failure=failure, usage=usage)
        if body == "Late fixture":
            (path / "late-result").write_text(str(accepted))
        return accepted

    patch.object(worker, "mark_dispatch", dispatch).start()
    patch.object(worker, "settle", publish).start()


def main() -> None:
    role, root = sys.argv[1:]
    path = Path(root)
    broker = os.environ["CELERY_BROKER_URL"]
    if not broker.startswith("redis+socket://") or "/e27-" not in broker:
        raise ValueError("Smoke broker must be an isolated socket")
    if role == "beat":
        entry = app.conf.beat_schedule["reconcile-tarot-attempts"]
        assert entry["task"] == "tarot.reconcile" and entry["schedule"] == 30
        # Keep the actual scheduler and task registration, excluding unrelated jobs.
        app.conf.beat_schedule = {"reconcile-tarot-attempts": {**entry, "schedule": 1}}
        app.start(["beat", "--loglevel=INFO", "--schedule", str(path / "beat.state")])
    elif role in {"worker", "worker-fail-once"}:
        phase = os.environ.get("E27_SMOKE_PHASE", "")
        if phase:
            _install_fault(path, phase)
        with respx.mock(assert_all_called=False, assert_all_mocked=True) as mock:

            async def reply(_: httpx.Request) -> httpx.Response:
                counter = path / "http.count"
                late = phase == "late" and not counter.exists()
                should_fail = role == "worker-fail-once" and not counter.exists()
                with counter.open("a", encoding="utf-8") as file:
                    file.write("send\n")
                if should_fail:
                    return httpx.Response(502)
                if late:
                    while not (path / "release").exists():
                        await asyncio.sleep(0.05)
                body = "Late fixture" if late else "Celery fixture"
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"content": json.dumps({"body": body})}, "finish_reason": "stop"}],
                        "usage": {"prompt_tokens": 30, "completion_tokens": 10, "total_tokens": 40},
                    },
                )

            mock.post("https://api.deepseek.com/chat/completions").mock(side_effect=reply)
            app.worker_main(
                [
                    "worker",
                    "--loglevel=INFO",
                    "-Q",
                    "celery",
                    "--pool=prefork",
                    "--concurrency=2" if phase else "--concurrency=1",
                    "--without-gossip",
                    "--without-mingle",
                ]
            )
    else:
        raise ValueError("Unknown smoke process role")


if __name__ == "__main__":
    main()
