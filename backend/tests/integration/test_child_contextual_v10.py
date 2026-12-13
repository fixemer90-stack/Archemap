"""E26.S05: persisted pair context is internal and precedes all chapter calls."""

from __future__ import annotations

from datetime import timedelta
from io import BytesIO
from typing import Any

import pytest
from pypdf import PdfReader
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.child import models
from app.modules.child.narrative import ChildSectionRenderInput
from app.modules.child.pdf import render_child_report_html, render_child_report_pdf
from app.modules.child.presentation import build_child_report_presentation
from app.modules.child.repository import ChildRepository
from app.modules.child.service import (
    run_claimed_full_generation,
)
from tests.integration.test_child_generation_lifecycle import NOW, CountingProvider, _seed_claimable_full_pipeline
from tests.unit.test_child.test_contextual_v10 import R1, R2, R3, R4

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_setup_database")]


@pytest.mark.parametrize(
    "body,accepted",
    [(R1, False), (R2, False), (R3, False), ("\n\n".join([R1, R2, R3]), False), (R4, True)],
    ids=["label", "diagnosis", "source", "combined", "warning"],
)
async def test_publication(db_session: AsyncSession, body: str, accepted: bool) -> None:
    seed, generation = await _seed_claimable_full_pipeline(db_session, idempotency_key="v10-probe")
    claim = await ChildRepository(db_session).claim_generation(
        generation_id=generation.generation_id, task_id="v10", now=NOW, lease_duration=timedelta(minutes=5)
    )
    assert claim is not None
    await db_session.commit()

    class Probe(CountingProvider):
        async def generate_segment(self, *, prompt: str, section_input: ChildSectionRenderInput) -> dict[str, Any]:
            raw = await super().generate_segment(prompt=prompt, section_input=section_input)
            if section_input.section_key == "current_age":
                assert section_input.contract_version == "child_section_render_input_v10"
                raw["body"] = body
            return raw

    provider = Probe()
    result = await run_claimed_full_generation(db_session, claim=claim, provider=provider, now=NOW)
    assert result.report_id and result.status == ("ready" if accepted else "narrative_failed")
    row = await db_session.scalar(
        select(models.ChildSegmentGeneration).where(
            models.ChildSegmentGeneration.generation_id == generation.generation_id,
            models.ChildSegmentGeneration.section_key == "current_age",
        )
    )
    assert row and row.content == (body if accepted else None)
    view = await build_child_report_presentation(db_session, owner_user_id=seed.owner_id, report_id=result.report_id)
    assert view["status"] == result.status
    pdf = PdfReader(BytesIO(render_child_report_pdf(view)))
    text = "".join((page.extract_text() or "") for page in pdf.pages)
    for surface in (str(view), render_child_report_html(view), text):
        for phrase in body.split("\n\n"):
            assert ("".join(phrase.split()) in "".join(surface.split())) is accepted
    assert provider.calls == 16 and provider.section_keys.count("current_age") == 1
