# ruff: noqa: RUF001
"""E26: distinguish the source of a fact from an author's hypothesis."""

import pytest
from tests.unit.test_child.test_thematic_signals_v5 import _signal_facts

from app.modules.child.narrative import ChildNarrativeValidationError
from app.modules.child.narrative_v7 import ChildProviderOutputV4, build_pair_input, validate_v7_output


def _check(text: str) -> str:
    pair = build_pair_input(_signal_facts(80))
    output = ChildProviderOutputV4(contract_version="child_segment_output_v4", section_key=pair.section_key, body=text)
    return validate_v7_output(output=output, section_input=pair).body


@pytest.mark.parametrize(
    "text",
    [
        "Вы отметили: Помогает пространство ИЛИ переключение внимания.",
        "Вы отметили: Принимает ограничение сразу ИЛИ после объяснения.",
        "Вы отметили, что удобнее показать или объяснить подробно.",
        "Если вчера было тяжело, попробуйте сделать паузу.",
        "Представьте, что на выходных ваш ребёнок разбил чашку и спрятался в комнате.",
        "Ребёнок может злиться потому что вы торопитесь.",
        "Иногда ребёнок злится не потому что вы торопитесь, а из-за самой перемены.",
        "Что, если ребёнок злится потому что вы торопитесь?",
    ],
)
def test_form_is_not_a_reason_to_reject_an_interpretation(text: str) -> None:
    assert _check(text) == text


@pytest.mark.parametrize(
    "text",
    [
        "На выходных ваш ребёнок разбил чашку и спрятался в комнате.",
        "Ребёнок злится потому что вы торопитесь.",
        "Вы отметили: Протестует ИЛИ замыкается.",
        "Вы отметили, что ребёнку помогает только переключение внимания.",
        "Вы отметили: помогает контакт, разговор или тихое присутствие.",
        "Если вчера было тяжело, дайте ребёнку лекарство.",
    ],
)
def test_new_observation_or_asserted_cause_is_not_a_hypothesis(text: str) -> None:
    with pytest.raises(ChildNarrativeValidationError):
        _check(text)


def test_extra_provider_fields_are_not_published_or_trusted() -> None:
    from pydantic import ValidationError

    from app.modules.child.narrative_v7 import ChildSegmentOutputV4

    pair = build_pair_input(_signal_facts(80))
    core = dict(contract_version="child_segment_output_v4", section_key=pair.section_key, body="Пауза.")
    raw = {**core, "_note": "hidden", "contract_version_ack": True, "title": "hidden", "cited_fact_ids": ["hidden"]}
    parsed = ChildProviderOutputV4.model_validate(raw)
    assert parsed.model_dump() == core
    saved = validate_v7_output(output=parsed, section_input=pair)
    assert "hidden" not in saved.model_dump_json()
    with pytest.raises(ValidationError):
        ChildSegmentOutputV4.model_validate(raw)
    for invalid in ({"body": None}, {"body": ""}, {"contract_version": "wrong"}):
        with pytest.raises(ValidationError):
            ChildProviderOutputV4.model_validate({**raw, **invalid})
    with pytest.raises(ValidationError):
        ChildProviderOutputV4.model_validate_json('{"body":')
    with pytest.raises(ChildNarrativeValidationError):
        validate_v7_output(output=parsed.model_copy(update={"section_key": "wrong"}), section_input=pair)


@pytest.mark.parametrize("value", ["87,92", "87,9", "87.9", "88", "87,920", "89,9", "87,90", "-87,9"])
def test_display_precision_not_arbitrary_tolerance(value: str) -> None:
    pair = build_pair_input(_signal_facts(80))
    fact = pair.owned_facts[0].model_copy(update={"score": 87.92})
    pair = pair.model_copy(update={"owned_facts": [fact], "reference_facts": []})
    output = ChildProviderOutputV4(
        contract_version="child_segment_output_v4", section_key=pair.section_key, body=f"Оценка {value} из 100."
    )
    if value in {"89,9", "87,90", "-87,9"}:
        with pytest.raises(ChildNarrativeValidationError):
            validate_v7_output(output=output, section_input=pair)
    else:
        assert validate_v7_output(output=output, section_input=pair).body == output.body
    assert fact.score == 87.92


@pytest.mark.parametrize(
    ("key", "text", "accepted"),
    [
        (
            "natural_contact",
            "Это не значит, что контакт всегда лёгкий или что он автоматически складывается в любой обстановке.",
            True,
        ),
        ("natural_contact", "В любой обстановке можно спросить, нужна ли помощь.", True),
        ("natural_contact", "Контакт всегда лёгкий в любой обстановке.", False),
        ("not_personal", "Это не обязательно означает, что он игнорирует взрослого намеренно.", True),
        ("not_personal", "Он игнорирует взрослого намеренно.", False),
        ("not_personal", "Ребёнок специально не слушается.", False),
        ("not_personal", "Не спешите решать, что ребёнок сделал это назло.", True),
        ("not_personal", "Ребёнок не делает этого назло.", True),
        ("not_personal", "Это не гарантия. Он делает это назло.", False),
        ("not_personal", "Вы можете специально выделить время для игры.", True),
        ("not_personal", "Вы не виноваты в том, что планы меняются.", True),
        ("not_personal", "Ничто не гарантирует успех.", True),
        ("not_personal", "Если вам трудно, напишите на test@example.org.", False),
    ],
)
def test_assertion_not_an_isolated_word(key: str, text: str, accepted: bool) -> None:
    section = build_pair_input(_signal_facts(80)).model_copy(update={"section_key": key, "pair_context": "Пауза."})
    output = ChildProviderOutputV4(contract_version="child_segment_output_v4", section_key=key, body=text)
    if accepted:
        assert validate_v7_output(output=output, section_input=section).body == text
    else:
        with pytest.raises(ChildNarrativeValidationError):
            validate_v7_output(output=output, section_input=section)


@pytest.mark.parametrize(
    "text", ["Он сделал это не намеренно.", "Ребёнок поступил так не назло.", "Он мог сделать это специально?"]
)
def test_denial_after_the_verb_is_not_an_assertion(text: str) -> None:
    assert _check(text) == text
