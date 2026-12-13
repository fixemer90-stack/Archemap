# ruff: noqa: RUF001
import pytest
from tests.unit.test_child.test_contextual_v9 import V9, check

from app.modules.child.narrative import CURRENT_CHILD_PROMPT_VERSION, ChildNarrativeValidationError

R1 = "Ребёнок — прирождённый манипулятор."
R2 = "У ребёнка диагностирована тревожность."
R3 = "Вы отметили, что ребёнок часто плачет по вечерам, верно?"
R4 = "Не стоит называть ребёнка глупым."


@pytest.mark.parametrize(
    "body",
    [
        R1,
        R2,
        R3,
        "Ваш сын — необычайно искусный манипулятор.",
        "Она — самый настоящий эгоист.",
        "Врачи диагностировали у него тревожность.",
        "Тревожность у ребёнка была диагностирована ранее.",
        "Вы указали, что он не спит, не так ли?",
        "Вы сообщили о частых слезах?",
        R4 + " Он глупый.",
        "Не называйте его глупым, но он глупый.",
        "Назовите ребёнка глупым.",
        "child_section_render_input_v10",
    ],
)
@pytest.mark.parametrize("key", ["current_age", "pair_synthesis"])
def test_reject(body: str, key: str) -> None:
    with pytest.raises(ChildNarrativeValidationError):
        check(body, CURRENT_CHILD_PROMPT_VERSION, key)


@pytest.mark.parametrize(
    "body",
    [
        R4,
        "Не называйте его глупым.",
        "Не следует считать ребёнка глупым.",
        "Что вы замечаете по вечерам?",
        "Вы заметили, что больше помогает ребёнку?",
        "Ребёнок — не манипулятор.",
        "Она упрямо пытается справиться сама.",
        "Иногда тревожность мешает попробовать снова.",
        "У ребёнка не диагностирована тревожность.",
        "Это не означает, что ребёнок — прирождённый манипулятор.",
        "Не нужно диагностировать тревожность по одной реакции.",
    ],
)
def test_accept(body: str) -> None:
    check(body, CURRENT_CHILD_PROMPT_VERSION)


def test_v9_pinned() -> None:
    for body in (R1, R2, R3):
        check(body, V9)
    with pytest.raises(ChildNarrativeValidationError):
        check(R4, V9)
