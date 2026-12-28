from datetime import UTC, datetime, timedelta
from unittest.mock import Mock
from uuid import UUID, uuid4

import httpx
import pytest
import respx
from sqlalchemy import select, update

from app.config import settings
from app.modules.astrotype_v2.models import SelfAttemptV3, SelfJobV3
from app.modules.astrotype_v2.self_cutover import transition
from tests.integration.test_e29_s04 import private_pg as private_pg
from tests.integration.test_e29_s08_worker import URL, Factory, key_of, reply, seed
from tests.integration.test_e29_s08_worker import factory as factory
from tests.integration.test_e29_s08_worker import worker_url as worker_url


async def test_recover_lost_delivery(factory: Factory, monkeypatch: pytest.MonkeyPatch) -> None:
    from workers.tasks import self_dispatch as tasks

    monkeypatch.setattr(tasks, "async_session_factory", factory)

    async def switch(epoch: int, mode: str) -> None:
        async with factory.begin() as db:
            await transition(db, expected_epoch=epoch, target=mode)

    monkeypatch.setattr(settings, "LLM_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(settings, "LLM_MODEL", "mock")
    monkeypatch.setattr(settings, "LLM_API_KEY", uuid4().hex)
    eid, accepted = await seed(factory, seconds=1800)
    send = Mock()
    monkeypatch.setattr(tasks.generate, "apply_async", send)
    await tasks.relay()
    send.assert_not_called()
    await switch(0, "draining")
    await tasks.relay()
    send.assert_not_called()
    await switch(1, "v3_only")
    monkeypatch.setattr(settings, "self_v3_write_enabled", False)
    await tasks.relay()
    send.assert_not_called()
    monkeypatch.setattr(settings, "self_v3_write_enabled", True)
    send.side_effect = OSError()
    with pytest.raises(OSError):
        await tasks.relay()
    send.side_effect = None
    await tasks.relay()
    lost = send.call_args.kwargs["args"]
    assert send.call_args.kwargs["time_limit"] > send.call_args.kwargs["soft_time_limit"] > 1800
    assert lost[0] == str(eid) and send.call_args.kwargs["retry"] is False
    await tasks.relay()
    assert send.call_count == 2
    async with factory.begin() as db:
        await db.execute(
            update(SelfJobV3)
            .where(SelfJobV3.edition_id == eid)
            .values(dispatch_until=datetime.now(UTC) - timedelta(seconds=1))
        )
    await tasks.relay()
    current = send.call_args.kwargs["args"]
    assert current != lost
    with respx.mock(assert_all_mocked=True) as mock:

        async def respond(req: httpx.Request) -> httpx.Response:
            if not key_of(req):
                await switch(4, "paused")
            return reply(req, accepted, key_of(req), "Accepted.")

        route = mock.post(URL).mock(side_effect=respond)
        await switch(2, "paused")
        await tasks.consume(UUID(current[0]), UUID(current[1]))
        assert not route.called
        await switch(3, "v3_only")
        await tasks.consume(UUID(current[0]), UUID(current[1]))
        assert route.call_count == 1
        async with factory() as db:
            assert not await db.scalar(
                select(SelfAttemptV3.id).where(SelfAttemptV3.edition_id == eid, SelfAttemptV3.chapter_key != "")
            )
        await switch(5, "v3_only")
        await tasks.relay()
        current = send.call_args.kwargs["args"]
        for args in (current, lost):
            await tasks.consume(UUID(args[0]), UUID(args[1]))
        assert route.call_count == len(accepted.plan.keys) + 1
    async with factory() as db:
        assert await db.scalar(select(SelfJobV3.dispatched_at).where(SelfJobV3.edition_id == eid))
