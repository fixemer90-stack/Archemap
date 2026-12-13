"""Offline worker tests: durable pair synthesis precedes concurrent chapters."""

from __future__ import annotations

import asyncio
import sys
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, MagicMock
from uuid import UUID, uuid4

import pytest
from tests.unit.test_child.test_content_v2 import _middle_facts

from app.modules.child import models, narrative, service
from app.modules.child.prompts.v1 import SECTION_METADATA
from app.modules.child.repository import ChildGenerationClaim

V7 = "child-section-prompt-v7"
PAIR = "pair_synthesis"


class Worker:
    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.facts = _middle_facts(contract_version="child-guidance-facts-v4", parent_score=78.0)
        self.report = models.ChildReport(
            id=uuid4(),
            version=1,
            generation_id=self.facts.generation_id,
            prompt_version=V7,
            status="deterministic_ready",
            child_profile_id=self.facts.child_id,
        )
        self.generation = models.ChildGeneration(
            generation_id=self.facts.generation_id,
            owner_user_id=uuid4(),
            child_profile_id=self.facts.child_id,
            questionnaire_session_id=uuid4(),
            operation="full_report",
            report_id=self.report.id,
            operation_payload={},
        )
        self.rows: dict[str, models.ChildSegmentGeneration] = {}
        self.calls: list[str] = []
        self.committed: dict[str, str] = {}
        self.checks: list[bool] = []
        self.active = self.peak = 0
        self.out_of_order = asyncio.Event()
        self.fail: dict[str, str] = {}
        self.provider = narrative.MockChildSegmentProvider()
        original = self.provider.generate_segment
        owner = asyncio.current_task()

        async def generate(*, prompt: str, section_input: narrative.ChildSectionRenderInput) -> dict[str, Any]:
            key = section_input.section_key
            self.calls.append(key)
            self.checks.append(
                self.committed.get(key) == "in_progress"
                and (
                    key == PAIR
                    or (
                        self.committed.get(PAIR) == "ready"
                        and section_input.model_dump(mode="json")["pair_context"] == self.rows[PAIR].content
                    )
                )
            )
            self.active += 1
            self.peak = max(self.peak, self.active)
            try:
                if key != PAIR and len(self.calls) == 2 and not self.fail:
                    # No batch barrier: a faster neighbor must be committed even
                    # while the first chapter has not received its response.
                    await asyncio.wait_for(self.out_of_order.wait(), timeout=10)
                await asyncio.sleep(0)
                match self.fail.get(key):
                    case "invalid":
                        return {}
                    case "timeout":
                        raise TimeoutError
                    case "reject":
                        raise RuntimeError
                return await original(prompt=prompt, section_input=section_input)
            finally:
                self.active -= 1

        monkeypatch.setattr(self.provider, "generate_segment", generate)

        async def commit() -> None:
            assert asyncio.current_task() is owner
            self.committed = {k: v.status for k, v in self.rows.items()}
            if any(k != PAIR and status == "ready" for k, status in self.committed.items()):
                self.out_of_order.set()

        async def store(*, row: models.ChildSegmentGeneration, claim_token: UUID | None) -> str:
            assert asyncio.current_task() is owner
            row.id = uuid4()
            row.lifecycle_token = claim_token
            self.rows[row.section_key] = row
            return "claimed"

        def propagate() -> None:
            error = sys.exception()
            assert error is not None
            raise error

        self.session = MagicMock(
            scalar=AsyncMock(return_value=self.report),
            commit=AsyncMock(side_effect=commit),
            rollback=AsyncMock(side_effect=propagate),
        )
        self.repo = SimpleNamespace(
            list_segment_generations=AsyncMock(side_effect=lambda **kw: tuple(self.rows.values())),
            claim_segment_intent=store,
            persist_terminal_segment=store,
            heartbeat_generation=AsyncMock(return_value=True),
            checkpoint_generation_assembly=AsyncMock(),
            publish_checkpointed_generation=AsyncMock(),
        )
        monkeypatch.setattr(service, "ChildRepository", lambda session: self.repo)
        monkeypatch.setattr(
            service,
            "ChildGuidanceFactsRepository",
            lambda session: SimpleNamespace(load_domain_facts=AsyncMock(return_value=self.facts)),
        )

    async def run(self) -> service.ChildGenerationRunResult:
        return await service.run_claimed_full_generation(
            self.session,
            claim=ChildGenerationClaim(generation=self.generation, claim_token=uuid4()),
            provider=self.provider,
        )


@pytest.mark.asyncio
async def test_pair_committed_before_bounded_parallel_chapters(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = Worker(monkeypatch)
    result = await worker.run()
    assert result.status == "ready"
    assert worker.calls[0] == PAIR
    assert 1 < worker.peak <= 4
    assert all(worker.checks)
    assert set(worker.rows) == {PAIR, *SECTION_METADATA}
    assert result.provider_calls == len(worker.calls) == len(set(worker.calls)) == 1 + 15
    assert set(worker.calls) == {key for key, row in worker.rows.items() if row.status == "ready"}
    payload = worker.repo.checkpoint_generation_assembly.await_args.kwargs["payload"]
    assert [row["section_key"] for row in payload["sections"]] == [
        key for key in SECTION_METADATA if key in worker.calls
    ]
    assert service._full_generation_prompt_version(worker.facts) == "child-section-prompt-v10"


@pytest.mark.asyncio
async def test_resume_retries_waiting_chapters_before_fresh_calls(monkeypatch: pytest.MonkeyPatch) -> None:
    worker = Worker(monkeypatch)
    worker.fail = dict.fromkeys(SECTION_METADATA, "reject")

    async def mark(*, section_key: str, diagnostics: dict[str, Any], **kwargs: Any) -> None:
        row = worker.rows[section_key]
        row.status = "retry_waiting"
        row.diagnostics = diagnostics
        row.error_code = "child_narrative_provider_failure"

    worker.repo.mark_segment_retry_waiting = mark
    worker.repo.release_generation_for_retry = AsyncMock(return_value=SimpleNamespace(status="narrative_retry_waiting"))
    assert (await worker.run()).status == "narrative_retry_waiting"
    waiting = {k for k, row in worker.rows.items() if row.status == "retry_waiting"}
    assert 1 < len(waiting) <= 4
    assert worker.active == 0
    # Recover all but one of the originally admitted requests. On a further
    # rejection that remaining request must not draw fresh work into its batch.
    remaining = min(waiting)
    worker.fail = {remaining: "reject"}
    worker.calls.clear()
    assert (await worker.run()).status == "narrative_retry_waiting"
    assert set(worker.calls) == waiting
    worker.calls.clear()
    assert (await worker.run()).status == "narrative_retry_waiting"
    assert worker.calls == [remaining]
    worker.calls.clear()
    worker.fail.clear()
    assert (await worker.run()).status == "ready"
    assert worker.calls[0] == remaining
    assert PAIR not in worker.calls
    assert not (set(worker.calls) & (waiting - {remaining}))


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["invalid", "timeout"])
async def test_failed_pair_fences_chapters_on_redelivery(monkeypatch: pytest.MonkeyPatch, failure: str) -> None:
    worker = Worker(monkeypatch)
    worker.fail[PAIR] = failure
    assert (await worker.run()).status == "narrative_failed"
    assert worker.committed == {PAIR: "failed"}
    worker.fail.clear()
    assert (await worker.run()).status == "narrative_failed"
    assert worker.calls == [PAIR]
    if failure == "timeout":
        assert worker.rows[PAIR].error_code == "child_narrative_provider_outcome_unknown"
