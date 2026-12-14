"""Subprocess entry points for the socket-only Tarot queue smoke."""

import json
import os
import sys
from pathlib import Path

import httpx
import respx

from workers.celery_app import app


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
        with respx.mock(assert_all_called=False, assert_all_mocked=True) as mock:

            def reply(_: httpx.Request) -> httpx.Response:
                counter = path / "http.count"
                should_fail = role == "worker-fail-once" and not counter.exists()
                with counter.open("a", encoding="utf-8") as file:
                    file.write("send\n")
                if should_fail:
                    return httpx.Response(502)
                return httpx.Response(
                    200,
                    json={
                        "choices": [
                            {"message": {"content": json.dumps({"body": "Celery fixture"})}, "finish_reason": "stop"}
                        ],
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
                    "--concurrency=1",
                    "--without-gossip",
                    "--without-mingle",
                ]
            )
    else:
        raise ValueError("Unknown smoke process role")


if __name__ == "__main__":
    main()
