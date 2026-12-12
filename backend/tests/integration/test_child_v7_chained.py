"""Failed-only V7 retries inherit the published chain, not arbitrary sibling rows."""

from datetime import timedelta
from typing import Any
from uuid import UUID

import pytest
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from app.modules.child.narrative import ChildSectionRenderInput
from app.modules.child.presentation import build_child_report_presentation
from app.modules.child.repository import ChildGenerationClaim, ChildLineageMismatchError, ChildRepository
from app.modules.child.service import (
    accept_narrative_retry_generation,
    run_claimed_full_generation,
    run_claimed_narrative_retry,
)
from tests.integration.test_child_generation_lifecycle import (
    NOW,
    CountingProvider,
    SelectiveProvider,
    _seed_claimable_full_pipeline,
)

pytestmark = [pytest.mark.asyncio, pytest.mark.usefixtures("_setup_database")]
PAIR = "pair_synthesis"
CHAPTER = "praise_recognition"


@pytest.mark.parametrize("unknown", [False, True])
async def test_failed_pair_then_failed_chapter_reuses_published_segments(
    db_session: AsyncSession, unknown: bool
) -> None:
    seed, full = await _seed_claimable_full_pipeline(db_session, idempotency_key="chain-full")
    repo = ChildRepository(db_session)
    assert isinstance(db_session.bind, AsyncEngine)
    sessions = async_sessionmaker(db_session.bind, expire_on_commit=False)

    async def claim(generation_id: UUID, minute: int) -> ChildGenerationClaim:
        result = await repo.claim_generation(
            generation_id=generation_id,
            task_id=str(generation_id),
            now=NOW + timedelta(minutes=minute),
            lease_duration=timedelta(minutes=5),
        )
        assert result is not None
        await db_session.commit()
        return result

    initial = await run_claimed_full_generation(
        db_session,
        claim=await claim(full.generation_id, 0),
        provider=SelectiveProvider(failed_sections={PAIR}),
        now=NOW,
    )
    assert initial.status == "narrative_failed" and initial.report_id is not None
    report_id = initial.report_id

    async def accept(key: str) -> UUID:
        result = await accept_narrative_retry_generation(
            db_session,
            owner_user_id=seed.owner_id,
            child_profile_id=seed.child_id,
            source_report_id=report_id,
            idempotency_key=key,
            dispatcher=lambda *, generation_id: str(generation_id),
            now=NOW,
        )
        return result.generation_id

    first = await accept("chain-a")
    stale = await accept("stale-sibling")
    repair = SelectiveProvider(failed_sections={CHAPTER})
    partial = await run_claimed_narrative_retry(
        db_session, claim=await claim(first, 1), provider=repair, now=NOW + timedelta(minutes=1)
    )
    assert partial.status == "narrative_failed" and repair.section_keys.count(PAIR) == 1
    rows = await repo.list_segment_generations(child_profile_id=seed.child_id, generation_id=first)
    saved = {row.section_key: (row.id, row.status, row.content) for row in rows}
    assert saved[PAIR][1] == "ready" and saved[CHAPTER][1] == "failed"
    assert len(saved) == 16
    second = await accept("chain-b")
    async with sessions() as reader:
        queued = await build_child_report_presentation(reader, owner_user_id=seed.owner_id, report_id=report_id)
        assert queued["metadata"]["generation_id"] == str(second)
        assert {item["key"]: item["body"] for item in queued["sections"]} == {
            key: value[2] for key, value in saved.items() if key != PAIR
        }

    class LastChapter(CountingProvider):
        async def generate_segment(self, *, prompt: str, section_input: ChildSectionRenderInput) -> dict[str, Any]:
            raw = await super().generate_segment(prompt=prompt, section_input=section_input)
            if unknown:
                raise TimeoutError
            return raw

    healthy = LastChapter()
    final = await run_claimed_narrative_retry(
        db_session, claim=await claim(second, 2), provider=healthy, now=NOW + timedelta(minutes=2)
    )
    assert healthy.section_keys == [CHAPTER]
    fenced = CountingProvider()
    blocked = await run_claimed_narrative_retry(
        db_session, claim=await claim(stale, 3), provider=fenced, now=NOW + timedelta(minutes=3)
    )
    assert blocked.status != "ready" and blocked.provider_calls == fenced.calls == 0
    if unknown:
        assert final.status == "narrative_failed" and final.provider_calls == 1
        with pytest.raises(ChildLineageMismatchError, match="unknown"):
            await accept("never-retry-unknown")
        return
    assert final.status == "ready" and final.provider_calls == 1
    assert await accept("chain-a") == first
    assert await accept("chain-b") == second
    with pytest.raises(ChildLineageMismatchError):
        await accept("already-ready")
    async with sessions() as reader:
        persisted = ChildRepository(reader)
        original = await persisted.list_segment_generations(
            child_profile_id=seed.child_id, generation_id=initial.generation_id
        )
        assert [(row.section_key, row.status) for row in original] == [(PAIR, "failed")]
        previous = await persisted.list_segment_generations(child_profile_id=seed.child_id, generation_id=first)
        assert {row.section_key: (row.id, row.status, row.content) for row in previous} == saved
        delta = await persisted.list_segment_generations(child_profile_id=seed.child_id, generation_id=second)
        assert [(row.section_key, row.status) for row in delta] == [(CHAPTER, "ready")]
        view = await build_child_report_presentation(reader, owner_user_id=seed.owner_id, report_id=report_id)
        assert view["status"] == "ready" and view["metadata"]["generation_id"] == str(second)
        expected = {key: value[2] for key, value in saved.items() if key != PAIR}
        expected[CHAPTER] = delta[0].content
        assert {item["key"]: item["body"] for item in view["sections"]} == expected
