"""Best-effort wakeup only; beat owns recovery from the committed queue."""

import logging
from concurrent.futures import ThreadPoolExecutor
from threading import BoundedSemaphore
from uuid import UUID

logger = logging.getLogger(__name__)
_WORKERS = 4
_pool = ThreadPoolExecutor(max_workers=_WORKERS, thread_name_prefix="tarot-publish")
_slots = BoundedSemaphore(_WORKERS)


def _publish(attempt_id: UUID) -> None:
    try:
        from workers.tasks.tarot import interpret_attempt

        interpret_attempt.apply_async(args=[str(attempt_id)], retry=False)
    except Exception:
        logger.warning("tarot_publish_unconfirmed")
    finally:
        _slots.release()


def enqueue(attempt_id: UUID) -> None:
    # Never queue an unbounded backlog or occupy the API's default executor.
    if not _slots.acquire(blocking=False):
        return
    try:
        _pool.submit(_publish, attempt_id)
    except Exception:
        _slots.release()
        logger.warning("tarot_publish_unscheduled")
