# ruff: noqa: RUF001
from collections import Counter
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.child import models, service
from app.modules.child.narrative import ChildSectionRenderInput
from app.modules.child.pdf import render_child_report_html
from app.modules.child.presentation import build_child_report_presentation
from app.modules.child.repository import ChildRepository
from tests.integration.test_child_generation_lifecycle import NOW, CountingProvider, _seed_claimable_full_pipeline

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_setup_database")]


@pytest.mark.parametrize(
    ("target", "persistent"),
    [("pair_synthesis", False), ("boundaries_rules", False), ("conflict_cycle", True), ("pair_synthesis", True)],
)
async def test_leak_retries_only_the_rejected_segment(db_session: AsyncSession, target: str, persistent: bool) -> None:
    seed, generation = await _seed_claimable_full_pipeline(db_session, idempotency_key="s06")
    gid = generation.generation_id

    class Leaking(CountingProvider):
        async def generate_segment(self, *, prompt: str, section_input: ChildSectionRenderInput) -> dict[str, Any]:
            raw = await super().generate_segment(prompt=prompt, section_input=section_input)
            if section_input.section_key == target and (persistent or self.section_keys.count(target) == 1):
                raw["body"] = "Не публиковать `pair_context`."
            return raw

    provider = Leaking()
    repo = ChildRepository(db_session)
    for attempt in range(2):
        clock = NOW + timedelta(minutes=attempt * 5)
        claim = await repo.claim_generation(
            generation_id=gid, task_id=f"s06-{attempt}", now=clock, lease_duration=timedelta(minutes=4)
        )
        assert claim
        await db_session.commit()
        result = await service.run_claimed_full_generation(db_session, claim=claim, provider=provider, now=clock)
        assert result.report_id
        view = await build_child_report_presentation(
            db_session, owner_user_id=seed.owner_id, report_id=result.report_id
        )
        assert "pair_context" not in str(view) and "pair_context" not in render_child_report_html(view)
        if attempt == 1:
            from io import BytesIO

            from pypdf import PdfReader

            from app.modules.child.pdf import render_child_report_pdf

            calls = provider.calls
            pages = PdfReader(BytesIO(render_child_report_pdf(view))).pages
            text = "".join("".join(page.extract_text().split()).removesuffix(str(n)) for n, page in enumerate(pages, 1))
            assert "pair_context" not in text and "Не публиковать".replace(" ", "") not in text
            assert provider.calls == calls
            if not persistent:
                assert len(view["sections"]) == 15
                assert all(s["body"] and "".join(s["body"].split()) in text for s in view["sections"])
        if attempt == 0:
            assert result.status == "narrative_retry_waiting"
            if target == "pair_synthesis":
                assert provider.section_keys == [target]
            row = await db_session.scalar(
                select(models.ChildSegmentGeneration)
                .where(models.ChildSegmentGeneration.section_key == target)
                .execution_options(populate_existing=True)
            )
            assert row and row.content is None and row.diagnostics["validation_reason"] == "technical_identifier"
            assert "pair_context" not in str(row.diagnostics)
        else:
            assert result.status == ("narrative_failed" if persistent else "ready")
            counts = Counter(provider.section_keys)
            assert counts.pop(target) == 2 and all(count == 1 for count in counts.values())
            if not persistent:
                assert len(counts) == 15
            if persistent and target == "pair_synthesis":
                assert not counts
