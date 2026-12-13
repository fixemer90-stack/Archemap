"""E26.S05: persisted pair context is internal and precedes all chapter calls."""

from __future__ import annotations

import asyncio
from datetime import timedelta
from typing import Any

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.modules.child import models
from app.modules.child.narrative import ChildSectionRenderInput
from app.modules.child.pdf import render_child_report_html
from app.modules.child.presentation import build_child_report_presentation
from app.modules.child.repository import ChildRepository
from app.modules.child.service import (
    accept_narrative_retry_generation,
    run_claimed_full_generation,
    run_claimed_narrative_retry,
)
from tests.integration.test_child_generation_lifecycle import NOW, CountingProvider, _seed_claimable_full_pipeline

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_setup_database")]

PAIR = "pair_synthesis"
CONTEXT = "Разный темп перехода от решения к действию стоит рассматривать как гипотезу."
BODY = "Если не спешить?" + "\n\n" + "Предложите ребёнку выбрать последний ход перед уходом."


@pytest.mark.parametrize(
    "version",
    ["child-section-prompt-v7", "child-section-prompt-v8", "child-section-prompt-v9", "child-section-prompt-v10"],
)
@pytest.mark.parametrize("failure", [None, PAIR, "praise_recognition"])
async def test_pair_synthesis_precedes_chapters_and_survives_recovery(
    db_session: AsyncSession, failure: str | None, version: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    if version != "child-section-prompt-v10":
        monkeypatch.setattr("app.modules.child.service._full_generation_prompt_version", lambda facts: version)
    seed, generation = await _seed_claimable_full_pipeline(db_session, idempotency_key="v7-synthesis")
    repo = ChildRepository(db_session)
    claim = await repo.claim_generation(
        generation_id=generation.generation_id, task_id="full", now=NOW, lease_duration=timedelta(minutes=5)
    )
    assert claim is not None
    await db_session.commit()
    assert isinstance(db_session.bind, AsyncEngine)
    sessions = async_sessionmaker(db_session.bind, expire_on_commit=False)
    observed: list[tuple[str, bool, bool]] = []
    active = peak = 0

    class Recorder(CountingProvider):
        async def generate_segment(self, *, prompt: str, section_input: ChildSectionRenderInput) -> dict[str, Any]:
            nonlocal active, peak
            key = section_input.section_key
            raw = await super().generate_segment(prompt=prompt, section_input=section_input)
            if key == PAIR:
                raw["body"] = CONTEXT
            else:
                active += 1
                peak = max(active, peak)
                try:
                    async with sessions() as reader:
                        stored = await reader.scalar(
                            select(models.ChildSegmentGeneration).where(
                                models.ChildSegmentGeneration.child_profile_id == seed.child_id,
                                models.ChildSegmentGeneration.section_key == PAIR,
                                models.ChildSegmentGeneration.status == "ready",
                            )
                        )
                        sent = section_input.model_dump(mode="json").get("pair_context")
                        observed.append((key, sent == CONTEXT, stored is not None and stored.content == CONTEXT))
                    await asyncio.sleep(0.02)
                finally:
                    active -= 1
                if key == "praise_recognition":
                    raw["body"] = BODY
            if key == failure and self is initial:
                if version in {"child-section-prompt-v9", "child-section-prompt-v10"}:
                    raw["body"] = "Это не диагноз, но у ребёнка СДВГ."  # noqa: RUF001
                else:
                    raw["section_key"] = "wrong"
            return raw

    initial = Recorder()
    result = await run_claimed_full_generation(db_session, claim=claim, provider=initial, now=NOW)
    assert initial.section_keys[0] == PAIR
    assert result.report_id is not None
    report_id = result.report_id
    if failure:
        assert result.status == "narrative_failed"
        if failure == PAIR:
            assert set(initial.section_keys) == {PAIR} and not observed
        accepted = await accept_narrative_retry_generation(
            db_session,
            owner_user_id=seed.owner_id,
            child_profile_id=seed.child_id,
            source_report_id=report_id,
            idempotency_key="v7-repair",
            now=NOW,
            dispatcher=lambda *, generation_id: str(generation_id),
        )
        retry_claim = await repo.claim_generation(
            generation_id=accepted.generation_id,
            task_id="retry",
            now=NOW + timedelta(minutes=1),
            lease_duration=timedelta(minutes=5),
        )
        assert retry_claim is not None
        await db_session.commit()
        repair = Recorder()
        recovered = await run_claimed_narrative_retry(
            db_session, claim=retry_claim, provider=repair, now=NOW + timedelta(minutes=1)
        )
        assert recovered.status == "ready"
        if failure == PAIR:
            assert repair.section_keys[0] == PAIR and repair.section_keys.count(PAIR) == 1
        else:
            assert repair.section_keys == [failure]
    else:
        assert result.status == "ready"
        assert initial.section_keys.count(PAIR) == 1
        assert len(set(initial.section_keys)) == len(initial.section_keys)
        assert 1 < peak < len(observed)
    assert observed and all(sent and committed for _, sent, committed in observed), observed
    async with sessions() as reader:
        report = await reader.get(models.ChildReport, report_id)
        assert report and report.prompt_version == version
        view = await build_child_report_presentation(reader, owner_user_id=seed.owner_id, report_id=report_id)
        assert view["status"] == "ready"
        sections = {s["key"]: s for s in view["sections"]}
        assert len(sections) == 15 and PAIR not in sections
        assert sections["praise_recognition"]["body"] == BODY
        assert CONTEXT not in str(view) and "СДВГ" not in str(view)
        html = render_child_report_html(view)
        assert CONTEXT not in html and all(line in html for line in BODY.splitlines() if line)
