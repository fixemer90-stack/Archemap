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
