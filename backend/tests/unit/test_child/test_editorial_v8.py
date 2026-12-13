# ruff: noqa: RUF001
import json
from uuid import uuid4

import httpx
import pytest
import respx
from tests.unit.test_child.test_content_v2 import _middle_facts

from app.modules.child import assembly, narrative
from app.modules.child.prompts.v1 import SECTION_METADATA, build_child_section_prompt
from app.modules.llm.providers.deepseek import DeepSeekProvider
from app.modules.llm.providers.openrouter import OpenRouterProvider

V8 = "child-section-prompt-v8"
PAIR = "pair_synthesis"


@pytest.mark.parametrize("name", ["deepseek", "openrouter"])
@pytest.mark.parametrize("version", [V8, "child-section-prompt-v9", "child-section-prompt-v10"])
async def test_real_wire_and_saved_hashes(name: str, version: str) -> None:
    facts = _middle_facts(contract_version="child-guidance-facts-v4", parent_score=78.0)
    pair = narrative._canonical_section_input(
        guidance_facts=facts, section_key=PAIR, prompt_version=version, pair_context=None
    )
    cls = DeepSeekProvider if name == "deepseek" else OpenRouterProvider
    provider = cls(api_key="fixture", model="fixture-model-v1", timeout_seconds=5, max_retries=0)
    adapter = narrative.StructuredChildSegmentProviderAdapter(
        provider=provider, provider_name=name, model_name=provider.model_name
    )
    url = (
        "https://api.deepseek.com/chat/completions"
        if name == "deepseek"
        else "https://openrouter.ai/api/v1/chat/completions"
    )
    context = None
    rows = []
    with respx.mock(assert_all_called=True) as router:
        route = router.post(url)
        for key in [PAIR, *SECTION_METADATA]:
            item = (
                pair
                if key == PAIR
                else next(
                    x
                    for x in narrative.build_child_section_inputs(facts, prompt_version=version, pair_context=context)
                    if x.section_key == key
                )
            )
            body = "Рабочая версия о темпе." if key == PAIR else "Контекст и граница.\n\nЧто меняет наблюдение?"
            response = dict(contract_version="child_segment_output_v4", section_key=key, body=body)
            route.mock(
                return_value=httpx.Response(200, json={"choices": [{"message": {"content": json.dumps(response)}}]})
            )
            row = await narrative.run_child_segment_generation(
                provider=adapter, section_input=item, guidance_facts=facts, pair_context=context
            )
            assert row.status == "ready" and row.content == body
            row.id = uuid4()
            row.lifecycle_token = uuid4()
            rows.append(row)
            messages = json.loads(route.calls[-1].request.content)["messages"]
            payload = json.loads(messages[-1]["content"])
            assert row.diagnostics["input_hash"] == narrative._stable_hash(payload)
            assert messages[0]["content"] == build_child_section_prompt(item)
            for private in [
                "owned_facts",
                "pair_context",
                "reference_facts",
                'boundaries"',
                "owned-",
                "source_kind",
                "signal_state",
                "approved_text",
                str(facts.child_id),
                str(facts.generation_id),
            ]:
                assert private not in str(messages)
            if key == PAIR:
                assert "Общее понимание отношений" not in payload
                context = assembly.verified_pair_context(facts, rows, prompt_version=version)
                assert context == body
            else:
                assert payload["Общее понимание отношений"] == context
                assert payload["Материалы этой главы"]
                if key == "current_age":
                    assert "Возрастной ориентир" in str(payload["Материалы этой главы"])
        assert len(route.calls) == 16
    assert (
        assembly.assemble_child_report_payload(guidance_facts=facts, segment_rows=rows, prompt_version=version)[
            "status"
        ]
        == "ready"
    )
    for other in {"child-section-prompt-v7", V8, "child-section-prompt-v9", "child-section-prompt-v10"} - {version}:
        with pytest.raises(narrative.ChildNarrativeValidationError):
            assembly.verified_pair_context(facts, rows, prompt_version=other)


@pytest.mark.parametrize("key", ["parent_style", "soothing_support", "boundaries_rules", "conflict_cycle", PAIR])
@pytest.mark.parametrize(
    "token",
    ["`pair_context`", "(owned_facts),", "reference_facts", "BOUNDARIES", "child_interaction_needs", "pair_synthesis"],
)
def test_technical_markers_are_not_prose(key: str, token: str) -> None:
    facts = _middle_facts(contract_version="child-guidance-facts-v4", parent_score=78.0)
    context = None if key == PAIR else "Версия."
    item = narrative._canonical_section_input(
        guidance_facts=facts, section_key=key, prompt_version=V8, pair_context=context
    )
    output = narrative.provider_output_schema(item).model_validate(
        dict(contract_version="child_segment_output_v4", section_key=key, body=f"В {token} есть ответ.")
    )
    with pytest.raises(narrative.ChildNarrativeValidationError, match="technical"):
        narrative.validate_segment_output(output=output, section_input=item, guidance_facts=facts, pair_context=context)


def test_author_sees_only_scoped_responses_not_a_promoted_hypothesis(monkeypatch: pytest.MonkeyPatch) -> None:
    from tests.unit.test_child import test_context_resolver as fixtures
    from tests.unit.test_child.test_thematic_signals_v5 import _signal_facts

    from app.modules.child.narrative_v8 import QUESTIONS, author_materials

    assert list(QUESTIONS) == list(SECTION_METADATA) and len(set(QUESTIONS.values())) == 15
    answers = fixtures._answers()
    monkeypatch.setattr(fixtures, "_answers", lambda: answers)
    answer = next(item for item in answers if item["question_key"] == "observation_soothing")
    for option, meaning, relation in [
        ("space", "пространство", "расходится"),
        ("talk", "разговор", "согласуется"),
        (None, "Нет наблюдения", None),
    ]:
        if option:
            answer["option"] = option
        facts = _signal_facts(80.0, observations=option is not None)
        context = "Взрослый может ценить порядок."
        inputs = {
            x.section_key: x
            for x in narrative.build_child_section_inputs(facts, prompt_version=V8, pair_context=context)
        }
        pair = narrative._canonical_section_input(guidance_facts=facts, section_key=PAIR, prompt_version=V8)
        for item, field in [(pair, "Материалы пары"), (inputs["soothing_support"], "Материалы этой главы")]:
            data = author_materials(item).root[field]
            (response,) = [
                f
                for f in data
                if f.get("Тема") == "успокоение" and f["Источник"] in {"Ответ взрослого", "Ограничение данных"}
            ]
            assert meaning in response["Содержание"]
            if relation:
                assert "ИЛИ" in response["Содержание"] and relation in response["Особенность"]
            else:
                assert response["Источник"] == "Ограничение данных"
        age = author_materials(inputs["current_age"]).root
        assert age["Общее понимание отношений"] == context
        assert all(f["Источник"] == "Возрастной ориентир" for f in age["Материалы этой главы"])
        assert "Ответ взрослого" not in str(age)


async def test_old_synthesis_cannot_authorize_new_chapter() -> None:
    from tests.unit.test_child.test_v7_readback import _pair

    facts = _middle_facts(contract_version="child-guidance-facts-v4", parent_score=78.0)
    row = await _pair(facts)
    old = assembly.verified_pair_context(facts, [row])
    assert old
    chapter = narrative.build_child_section_inputs(facts, prompt_version=V8, pair_context=old)[0]
    with pytest.raises(narrative.ChildNarrativeValidationError, match="verified pair"):
        await narrative.run_child_segment_generation(
            provider=narrative.MockChildSegmentProvider(), section_input=chapter, guidance_facts=facts, pair_context=old
        )
