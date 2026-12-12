# ruff: noqa: RUF001
"""Offline tests of the pair/chapter writer contract."""

import json
from uuid import uuid4

import httpx
import pytest
import respx
from tests.unit.test_child.test_narrative_v6 import _facts

from app.modules.child.narrative import (
    CURRENT_CHILD_PROMPT_VERSION,
    ChildNarrativeValidationError,
    MockChildSegmentProvider,
    StructuredChildSegmentProviderAdapter,
    build_child_section_inputs,
    build_child_segment_intent,
    run_child_segment_generation,
)
from app.modules.child.narrative_v7 import ChildProviderOutputV4, build_pair_input, validate_v7_output
from app.modules.llm.providers.deepseek import DeepSeekProvider
from app.modules.llm.providers.openrouter import OpenRouterProvider


def test_changed_missing_and_contradictory_observation_reach_both_stages(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.unit.test_child import test_context_resolver as fixtures
    from tests.unit.test_child.test_thematic_signals_v5 import _signal_facts

    answers = fixtures._answers()
    monkeypatch.setattr(fixtures, "_answers", lambda: answers)
    answer = next(item for item in answers if item["question_key"] == "observation_soothing")
    for option, state, meaning in (
        ("space", "observation_opposes_interaction_expectation", "пространство"),
        ("talk", "observation_confirms_interaction_expectation", "разговор"),
        (None, "selected_observation_missing", "Нет наблюдения"),
    ):
        if option is not None:
            answer["option"] = option
        facts = _signal_facts(80.0, observations=option is not None)
        chapter = next(
            item
            for item in build_child_section_inputs(facts, prompt_version=CURRENT_CHILD_PROMPT_VERSION)
            if item.section_key == "soothing_support"
        )
        for stage in (build_pair_input(facts), chapter):
            basis = [f for f in stage.model_dump()["owned_facts"] if f["topic"] == "soothing"]
            assert len(basis) == 1 and basis[0]["signal_state"] == state
            assert meaning in basis[0]["meaning"]
            assert ("ИЛИ" in basis[0]["meaning"]) is (option is not None)


@pytest.mark.asyncio
async def test_pair_and_chapters_share_schema_and_separate_provenance() -> None:
    assert CURRENT_CHILD_PROMPT_VERSION == "child-section-prompt-v7"

    facts = _facts()
    pair = build_pair_input(facts)
    assert pair.section_key == "pair_synthesis"
    provider = MockChildSegmentProvider()
    row = await run_child_segment_generation(provider=provider, section_input=pair, guidance_facts=facts)
    assert row.status == "ready" and row.content
    inputs = build_child_section_inputs(facts, prompt_version=CURRENT_CHILD_PROMPT_VERSION, pair_context=row.content)
    assert len(inputs) == 15 and pair.section_key not in {i.section_key for i in inputs}
    assert build_child_section_inputs(facts)[0].contract_version == "child_section_render_input_v5"
    chapter = next(i for i in inputs if i.owned_facts)
    result = await run_child_segment_generation(
        provider=provider, section_input=chapter, guidance_facts=facts, pair_context=row.content
    )
    for item, saved in ((pair, row), (chapter, result)):
        assert saved.status == "ready"
        assert "approved_text" not in item.model_dump_json()
        assert saved.diagnostics["output"] == {
            "contract_version": "child_segment_output_v4",
            "section_key": item.section_key,
            "title": item.section_title,
            "body": saved.content,
            "cited_fact_ids": list(item.owned_fact_ids),
        }
        assert len(saved.evidence_refs) == len(item.owned_facts)


@pytest.mark.parametrize(
    "body",
    [
        "Пауза.",
        "Что в вашей семье помогает перейти от игры к ужину?",
        "Если вы заметили усталость, можно немного замедлиться.",
        "Не обязательно потому что ребёнок против. Ему может быть непросто закончить игру.",
        "Что, если ребёнок медлит потому что ещё выбирает последний ход?",
        "Можно напомнить о том, что помогало раньше, если такой опыт был.",
        "Для вас решение идти уже означает, что пора вставать. Для ребёнка это может быть только началом "
        "прощания с игрой.\n\nТогда вы оба согласны, что пора уходить, но по-разному понимаете, "
        "когда заканчивается «сейчас».",
        "Что меняется, если дать ребёнку самому выбрать последний ход перед уходом?",
        "Представьте: вы прервали игру, и ребёнок заплакал. Что вы сделаете?",
    ],
)
@pytest.mark.asyncio
async def test_openrouter_request_and_free_paragraphs(body: str) -> None:
    facts = _facts()
    context = "Одинаково ли понимается конец игры?"
    chapter = next(
        i
        for i in build_child_section_inputs(facts, prompt_version=CURRENT_CHILD_PROMPT_VERSION, pair_context=context)
        if i.section_key == "child_interaction_needs"
    )
    provider = OpenRouterProvider(api_key="test-key", model="fixture-model-v1", timeout_seconds=5, max_retries=0)
    adapter = StructuredChildSegmentProviderAdapter(
        provider=provider, provider_name="openrouter", model_name=provider.model_name
    )
    response = {"contract_version": "child_segment_output_v4", "section_key": chapter.section_key, "body": body}
    with respx.mock(assert_all_called=True) as router:
        route = router.post("https://openrouter.ai/api/v1/chat/completions").mock(
            return_value=httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(response)}}]})
        )
        row = await run_child_segment_generation(
            provider=adapter, section_input=chapter, guidance_facts=facts, pair_context=context
        )
    assert row.status == "ready" and row.content == body
    messages = json.loads(route.calls[0].request.content)["messages"]
    payload = json.loads(messages[-1]["content"])
    assert payload["pair_context"] == context and payload["age_stage"] == facts.age_stage
    assert any(f["scale"] and f["score"] is not None for f in payload["owned_facts"])
    for key in (
        "approved_text",
        "action_code",
        "claims",
        "evidence_refs",
        str(facts.child_id),
        str(facts.age_snapshot_id),
        str(facts.generation_id),
    ):
        assert key not in str(messages)


@pytest.mark.parametrize(
    "body",
    [
        "Возможно, вчера вы прервали игру, и ребёнок заплакал.",
        "Вы сказали: «Пора домой».",
        "Предупреждение уже помогало этому ребёнку.",
        "Вы заметили, что он успокаивается от объятий.",
        "Ребёнку 14 лет.",
        "Ваш результат — 99 из 100.",
        "Ребёнок делает это назло.",
        "Пауза.\n\nНапример, дайте ребёнку лекарство.",
        "У него СДВГ.",
        "Это гарантирует успех.",
        "Причина в том, что вы спешите.",
    ],
)
def test_unsupported_or_unsafe_synthesis_is_rejected(body: str) -> None:
    pair = build_pair_input(_facts())
    output = ChildProviderOutputV4(contract_version="child_segment_output_v4", section_key=pair.section_key, body=body)
    with pytest.raises(ChildNarrativeValidationError):
        validate_v7_output(output=output, section_input=pair)


@pytest.mark.asyncio
@pytest.mark.parametrize("context", [None, "подмена"])
async def test_preview_or_wrong_context_cannot_authorize_dispatch(context: str | None) -> None:
    facts = _facts()
    chapter = next(
        i
        for i in build_child_section_inputs(facts, prompt_version=CURRENT_CHILD_PROMPT_VERSION, pair_context=context)
        if i.owned_facts
    )
    provider = MockChildSegmentProvider()
    trusted = "другая версия" if context else None
    with pytest.raises(ChildNarrativeValidationError):
        build_child_segment_intent(
            provider=provider,
            section_input=chapter,
            guidance_facts=facts,
            pair_context=trusted,
            lifecycle_token=uuid4(),
        )
    with pytest.raises(ChildNarrativeValidationError):
        await run_child_segment_generation(
            provider=provider, section_input=chapter, guidance_facts=facts, pair_context=trusted
        )


def test_friction_context_includes_scoped_sources_without_reassigning_ownership() -> None:
    chapter = next(
        item
        for item in build_child_section_inputs(_facts(), prompt_version=CURRENT_CHILD_PROMPT_VERSION)
        if item.section_key == "friction_zones"
    )
    references = chapter.model_dump()["reference_facts"]
    assert {item["source_kind"] for item in references} >= {"parent_style", "child_needs"}
    assert any(
        item["topic"] == "transitions" and item["signal_state"] == "observed_context_is_variable" for item in references
    )
    assert all(item["topic"] in (None, "transitions", "boundaries") for item in references)
    assert not {item["id"] for item in references}.intersection(chapter.owned_fact_ids)


@pytest.mark.asyncio
@pytest.mark.parametrize("unsafe", [False, True])
async def test_deepseek_synthesis_request_and_redacted_failure(unsafe: bool) -> None:
    facts = _facts()
    pair = build_pair_input(facts)
    body = "Вчера вы прервали игру." if unsafe else "Не расходятся ли ожидания в момент перехода?"
    provider = DeepSeekProvider(api_key="test-key", model="fixture-model", timeout_seconds=5, max_retries=0)
    adapter = StructuredChildSegmentProviderAdapter(
        provider=provider, provider_name="deepseek", model_name=provider.model_name
    )
    response = {"contract_version": "child_segment_output_v4", "section_key": pair.section_key, "body": body}
    with respx.mock(assert_all_called=True) as router:
        route = router.post("https://api.deepseek.com/chat/completions").mock(
            return_value=httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(response)}}]})
        )
        row = await run_child_segment_generation(provider=adapter, section_input=pair, guidance_facts=facts)
    messages = json.loads(route.calls[0].request.content)["messages"]
    payload = json.loads(messages[-1]["content"])
    assert payload["pair_context"] is None and payload["section_key"] == "pair_synthesis"
    assert {f["source_kind"] for f in payload["owned_facts"]} >= {"parent_style", "child_needs", "interaction"}
    assert "approved_text" not in str(messages) and str(facts.child_id) not in str(messages)
    if unsafe:
        assert row.status == "failed" and row.content is None and not row.evidence_refs
        assert row.diagnostics["validation_reason"] == "semantic_validation"
        assert body not in str(row.diagnostics)
    else:
        assert row.status == "ready" and row.content == body
