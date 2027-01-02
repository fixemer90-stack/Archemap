"""Read both editions with real grants before and after the writer is disabled."""

import json
from datetime import UTC, datetime, timedelta
from io import BytesIO
from unittest.mock import AsyncMock
from uuid import UUID, uuid4

import httpx
import pytest
from pypdf import PdfReader
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.dependencies import get_current_user
from app.main import app
from app.modules.authorization.models import Entitlement
from app.modules.career import models, router
from app.modules.career.router import _require_career_access
from app.modules.payments.models import Payment
from app.modules.payments.service import PaymentsService
from app.modules.users.models import User
from tests.integration.test_career_resume import resume_profile as resume_profile
from tests.integration.test_e19_s15_publish import deliver
from tests.integration.test_e19_s15_publish import job as job
from tests.unit.test_career.test_e19_s15_pdf import EXAMPLE


async def test_archive(
    job: UUID, client: httpx.AsyncClient, db_session: AsyncSession, monkeypatch: pytest.MonkeyPatch
) -> None:
    # resume_profile bypasses the policy for unrelated tests. Restore the real gate.
    monkeypatch.setattr(router, "_require_career_access", _require_career_access)
    db = db_session
    old = (await db.scalars(select(models.CareerReport))).one()
    owner = (await db.scalars(select(User))).one().id
    other = uuid4()
    db.add(
        User(
            id=other,
            email=f"{other}@example.com",
            name="Other",
            hashed_password=uuid4().hex,
            is_active=True,
            is_verified=True,
        )
    )
    await db.flush()
    grants = []
    for uid in (owner, other):
        payment = Payment(
            user_id=uid, provider="test", amount=1.0, currency="RUB", status="succeeded", description="Career"
        )
        db.add(payment)
        await db.flush()
        grant = Entitlement(
            user_id=uid,
            product="career",
            status="active",
            source_payment_id=payment.id,
            starts_at=datetime.now(UTC) - timedelta(days=1),
        )
        db.add(grant)
        grants.append(grant)
    legacy = {"section_key": "professional_summary", "title": "Профиль", "body": "Архивное заключение."}
    db.add(
        models.CareerSegmentGeneration(
            career_profile_id=old.career_profile_id,
            chart_id=old.chart_id,
            generation_id=old.generation_id,
            section_key=legacy["section_key"],
            status="ready",
            prompt_version=old.prompt_version,
            output_payload=legacy,
        )
    )
    await db.commit()
    calls: list[str] = []

    async def send(_transport: object, request: httpx.Request) -> httpx.Response:
        proof = "response_format" in json.loads(request.content)
        calls.append("proof" if proof else "author")
        body = json.dumps(dict(version="proof_v2", corrections=[], title_hint=None)) if proof else EXAMPLE
        return httpx.Response(
            200, json={"choices": [{"message": {"content": body}, "finish_reason": "stop"}]}, request=request
        )

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", send)
    await deliver(job)
    new = (await db.scalars(select(models.CareerReport).filter_by(generation_id=job))).one()
    ids = [str(new.id), str(old.id)]
    await db.commit()
    reconcile = AsyncMock()
    monkeypatch.setattr(PaymentsService, "reconcile_latest_pending_provider_payment", reconcile)
    for enabled in (True, False):
        monkeypatch.setattr(settings, "CAREER_EXPERT_ENABLED", enabled)
        await db.execute(text("SET TRANSACTION READ ONLY"))
        for rid in ids:
            base = f"/api/v1/career/reports/{rid}"
            app.dependency_overrides[get_current_user] = lambda: owner
            history = await client.get(base + "/versions")
            assert history.status_code == 200
            assert [v["report_id"] for v in history.json()["versions"]] == ids
            response = await client.get(base)
            assert response.status_code == 200
            web = response.json()
            assert web["report_id"] == rid
            sections = await client.get(base + "/sections")
            assert sections.status_code == 200
            assert [s["payload"] for s in sections.json()["sections"]] == web["sections"]
            pdf = await client.get(base + "/pdf")
            assert pdf.status_code == 200 and pdf.content.startswith(b"%PDF")
            pages = PdfReader(BytesIO(pdf.content)).pages
            prose = " ".join(
                " ".join(page.extract_text().strip().removesuffix(f"Астротип · {i}").split())
                for i, page in enumerate(pages, 1)
            )
            if rid == ids[0]:
                doc = web["assembled_payload"]
                assert doc == new.assembled_payload
                assert prose == " ".join(block["text"].replace("**", "") for block in doc["blocks"])
            else:
                assert web["sections"] == [legacy] and legacy["body"] in prose
            app.dependency_overrides[get_current_user] = lambda: other
            for suffix in ("", "/sections", "/versions", "/pdf"):
                denied = await client.get(base + suffix)
                assert denied.status_code == 404
                assert "content-disposition" not in denied.headers
                assert "Архивное" not in denied.text and "замечаете" not in denied.text
        await db.commit()
    grants[0].status = "revoked"
    await db.commit()
    app.dependency_overrides[get_current_user] = lambda: owner
    for rid in ids:
        for suffix in ("", "/pdf"):
            locked = await client.get(f"/api/v1/career/reports/{rid}{suffix}")
            assert locked.status_code == 402 and not locked.content.startswith(b"%PDF")
    assert calls == ["author", "proof"]
    reconcile.assert_not_awaited()
