"""Historical Self PDFs must not rely on new order admission or provider calls."""

import httpx
import pytest
import respx
from sqlalchemy import update

from app.config import settings
from app.core.security import create_access_token
from app.modules.astrotype_v2 import models as m
from app.modules.users.models import User
from tests.integration.test_e29_s08 import Sessions
from tests.integration.test_e29_s08 import jobs_template as jobs_template
from tests.integration.test_e29_s08 import private_pg as private_pg
from tests.integration.test_e29_s08 import sessions as sessions
from tests.integration.test_e29_s09_access import client as client
from tests.integration.test_e29_s09_access import legacy
from tests.integration.test_e29_s09_progress import BASE
from tests.integration.test_e29_s11 import pages


async def test_e29_14_10_archive(
    client: httpx.AsyncClient, sessions: Sessions, monkeypatch: pytest.MonkeyPatch
) -> None:
    uid, _, rid, _ = await legacy(sessions)
    marker = "Preserved edition"
    async with sessions.begin() as db:
        await db.execute(
            update(m.NatalReport).filter_by(id=rid).values(narrative_payload={"sections": [{"body": marker}]})
        )
    monkeypatch.setattr(settings, "self_v3_write_enabled", False)
    client.cookies.set("access_token", create_access_token(str(uid))[0])
    path = f"{BASE}/{rid}/pdf"
    with respx.mock(assert_all_mocked=True) as mock:
        result = await client.get(path)
        assert result.status_code == 200 and result.content.startswith(b"%PDF")
        assert marker in " ".join(pages(result.content))
        assert "no-store" in result.headers["cache-control"]
        async with sessions.begin() as db:
            await db.execute(update(User).filter_by(id=uid).values(is_verified=False))
        denied = await client.get(path)
        assert denied.status_code == 403 and b"%PDF" not in denied.content
        assert not mock.calls
