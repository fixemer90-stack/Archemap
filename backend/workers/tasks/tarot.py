"""Celery entry points for the Tarot attempt ledger."""

import logging
from uuid import UUID

from app.infrastructure.celery_async import run_async_in_worker
from app.infrastructure.database import async_session_factory
from app.modules.tarot.interpret import interpret
from app.modules.tarot.recovery import collect_due
from workers.celery_app import app

logger = logging.getLogger(__name__)


@app.task(name="tarot.interpret", ignore_result=True)  # type: ignore[untyped-decorator]
def interpret_attempt(attempt_id: str) -> None:
    try:
        parsed = UUID(attempt_id)
        if str(parsed) != attempt_id:
            return
    except (ValueError, AttributeError, TypeError):
        return
    try:
        run_async_in_worker(interpret(async_session_factory, parsed))
    except Exception:
        # Attempt recovery uses the committed marker, not exception logging or autoretry.
        logger.warning("tarot_interpret_interrupted")


@app.task(name="tarot.reconcile", ignore_result=True)  # type: ignore[untyped-decorator]
def reconcile_attempts() -> None:
    try:
        due = run_async_in_worker(collect_due(async_session_factory))
    except Exception:
        logger.warning("tarot_reconcile_interrupted")
        return
    for attempt_id in due:
        try:
            interpret_attempt.apply_async(args=[str(attempt_id)], retry=False)
        except Exception:
            # Broker acceptance is unknown; leave the durable deadline alone.
            logger.warning("tarot_publish_unconfirmed")
