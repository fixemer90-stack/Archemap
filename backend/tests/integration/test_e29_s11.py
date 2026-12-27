"""Self PDF acceptance: synthetic editions, socket-only migrated PostgreSQL."""

from io import BytesIO
from unittest.mock import AsyncMock, Mock
from uuid import UUID, uuid4

import httpx
import pytest
from pypdf import PdfReader
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.astrotype_v2 import router
from app.modules.astrotype_v2.self_jobs import Jobs
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_progress import BASE, login
from tests.integration.test_e29_s09_switch import active, admit, generate, setup


def pages(data: bytes) -> list[str]:
    return [p.extract_text() for p in PdfReader(BytesIO(data)).pages]


async def test_e29_11_01_source(client: httpx.AsyncClient, sessions: Sessions, monkeypatch: pytest.MonkeyPatch) -> None:
    source, _, accepted = await setup(sessions)
    old = await admit(sessions, source, uuid4())
    await login(client, sessions, old)
    await generate(sessions, old, accepted, label="Original")
    new = await admit(sessions, source, uuid4())
    jobs = Jobs(sessions)
    with monkeypatch.context() as prepare:
        prepare.setattr(jobs, "publish", AsyncMock())
        await generate(sessions, new, accepted, jobs=jobs, label="Replacement")
    assert await active(sessions, source) == old
    lock = router._lock_report_owner

    async def switch(db: AsyncSession, user_id: UUID, *, retry: bool = False) -> None:
        # Request already dispatched with the old ID; commit the prepared successor before taking the read lock.
        await jobs.publish(new)
        await lock(db, user_id, retry=retry)

    send = AsyncMock(side_effect=AssertionError("unexpected model request"))
    calculate = Mock(side_effect=AssertionError("unexpected recalculation"))
    with monkeypatch.context() as export:
        export.setattr(router, "_lock_report_owner", switch)
        export.setattr("app.modules.astrotype_v2.llm_segments.send_self", send)
        export.setattr("app.chart_engine.ephemeris._compute_real", calculate)
        response = await client.get(f"{BASE}/{old}/pdf")
    assert await active(sessions, source) == new
    assert response.status_code == 200
    text = " ".join(pages(response.content))
    assert text.count("Original") == 10 and "Replacement" not in text
    assert str(old) in response.headers["content-disposition"]
    send.assert_not_called()
    calculate.assert_not_called()
