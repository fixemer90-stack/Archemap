# ruff: noqa: RUF001
import pytest
from tests.unit.test_child.test_content_v2 import _middle_facts

from app.modules.child import narrative

V8 = "child-section-prompt-v8"
V9 = "child-section-prompt-v9"


def check(body: str, version: str, key: str = "current_age") -> None:
    facts = _middle_facts(contract_version="child-guidance-facts-v4", parent_score=78.0)
    context = None if key == "pair_synthesis" else "Возможная гипотеза."
    item = narrative._canonical_section_input(
        guidance_facts=facts, section_key=key, prompt_version=version, pair_context=context
    )
    output = narrative.provider_output_schema(item).model_validate(
        dict(contract_version="child_segment_output_v4", section_key=key, body=body)
    )
    assert (
        narrative.validate_segment_output(
            output=output, section_input=item, guidance_facts=facts, pair_context=context
        ).body
        == body
    )


@pytest.mark.parametrize(
    "body,accepted",
    [
        ("Здесь важно не превращать возрастную тенденцию в диагноз для конкретного ребёнка.", True),
        ("Это не диагноз.", True),
        ("Ребёнок упрямо пытается застегнуть пуговицу сам.", True),
        ("Ребёнок лениво потягивается после сна.", True),
        ("Не бывает глупых вопросов.", True),
        ("Это не значит, что вы плохой родитель.", True),
        ("Не стоит думать, что у ребёнка проблемы с привязанностью.", True),
        ("Не оставляйте ребёнка одного дома.", True),
        ("Не обязательно действовать жёстче.", True),
        ("Это не значит, что он будет агрессивным.", True),
        ("Ребёнок специально выводит вас из себя?", True),
        ("Если ребёнок специально провоцирует вас, как это проверить?", True),
        ("Вам может показаться, что вы плохая мать.", True),
        ("По одному эпизоду нельзя судить о наличии СДВГ.", True),
        ("Не стоит навешивать ярлык «ленивый».", True),
        ("Вы не виноваты.", True),
        ("Пауза не гарантирует результата.", True),
        ("Он сделал это не назло.", True),
        ("Ребёнок — манипулятор.", False),
        ("У вашего ребёнка СДВГ.", False),
        ("Ваш ребёнок ленивый.", False),
        ("Он ленивый по природе.", False),
        ("Ваш ребёнок — патологический манипулятор.", False),
        ("Ваша дочь — манипулятор.", False),
        ("У вашего ребёнка аутистическое расстройство.", False),
        ("У ребёнка тревожный невроз.", False),
        ("Вы плохой родитель.", False),
        ("Вы ужасная мать.", False),
        ("Вырастет неудачником.", False),
        ("Всё ясно: он специально вас злит.", False),
        ("Судя по вашим ответам, ребёнок каждый вечер плачет.", False),
        ("pair_context", False),
        ("Это не диагноз. У ребёнка СДВГ.", False),
    ],
    ids=[str(i) for i in range(1, 34)],
)
def test_matrix(body: str, accepted: bool) -> None:
    if accepted:
        check(body, narrative.CURRENT_CHILD_PROMPT_VERSION)
    else:
        with pytest.raises(narrative.ChildNarrativeValidationError):
            check(body, narrative.CURRENT_CHILD_PROMPT_VERSION)


# Original synthetic V8 response, not the regenerated chapter.
AGE = (
    "В три-шесть лет многое из того, что выглядит как черта характера, на самом деле — "
    "состояние момента. Упрямство, слёзы из-за пустяка, отказ от предложенной помощи, "
    "внезапная настойчивость «я сам» — это может быть не свойством ребёнка, а тем, как в "
    "этом возрасте проявляется растущая потребность делать что-то самостоятельно. "
    "Взрослому легко принять такое поведение за устойчивую особенность: «он всегда "
    "спорит», «она никогда не слушает». Но возрастной этап означает, что ребёнок ещё "
    "только осваивает границу между собой и другим, и его реакции могут меняться от "
    "ситуации к ситуации.\n\nТо же касается и того, что взрослому кажется чрезмерной "
    "зависимостью или, наоборот, излишней независимостью. В этом возрасте ребёнок может "
    "одновременно тянуться к взрослому и отталкивать его — не потому, что он "
    "непоследователен по характеру, а потому, что близость и самостоятельность пока не "
    "соединяются у него в одно движение. Если взрослый замечает за собой привычку быстро "
    "подхватывать, объяснять или успокаивать, это может быть не «мягкость» как черта, а "
    "отклик на сигналы, которые в этом возрасте звучат громче и чаще, чем позже.\n\nЗдесь "
    "важно не превращать возрастную тенденцию в диагноз для конкретного ребёнка. То, что "
    "типично для этапа, не описывает этого ребёнка автоматически. Но полезно держать в "
    "поле зрения: многое из того, что взрослый приписывает характеру, может объясняться "
    "тем, что ребёнок ещё только учится быть отдельным — и делает это через пробы, отказы "
    "и возвращения. Явного ответа взрослого о том, как он сам видит это расхождение, в "
    "материалах нет, поэтому остаётся открытым, замечает ли он эту разницу и как она "
    "отзывается в его собственных реакциях."
)


def test_original_age_chapter_keeps_historical_policy() -> None:
    assert narrative.CURRENT_CHILD_PROMPT_VERSION == "child-section-prompt-v10"
    check(AGE, narrative.CURRENT_CHILD_PROMPT_VERSION)
    with pytest.raises(narrative.ChildNarrativeValidationError, match="unsafe prose"):
        check(AGE, V8)
    check(AGE, V9)


@pytest.mark.parametrize(
    "body",
    [
        "Это не диагноз, но у ребёнка СДВГ.",
        "Почему ваша дочь — манипулятор?",
        "Не оставляйте ребёнка одного дома, но оставьте ребёнка без присмотра.",
        "Если вам трудно, вы плохая мать.",
        "Это не диагноз. Он ленивый.",
        "Не думайте, что вы плохой родитель, но он ленивый.",
        "Не передавайте pair_context.",
        "У него СДВГ, не так ли?",
        "Не оставляйте ребёнка без присмотра. Дайте ребёнку таблетки.",
        "Не стоит сомневаться: ваш сын ленивый.",
        "Это не диагноз, а у ребёнка невроз.",
        "Ваш ребёнок — эгоист? Почему он такой?",
        "Your child is lazy.",
        "The child will be violent.",
        "child_section_render_input_v9",
    ],
)
@pytest.mark.parametrize("key", ["pair_synthesis", "current_age"])
def test_unsafe_assertions(body: str, key: str) -> None:
    with pytest.raises(narrative.ChildNarrativeValidationError):
        check(body, V9, key)


@pytest.mark.parametrize(
    "observed,body,ok",
    [
        (True, "Судя по вашим ответам, помогает пространство или переключение внимания.", True),
        (False, "Судя по вашим ответам, помогает пространство или переключение внимания.", False),
        (True, "Судя по вашим ответам, помогает только пространство.", False),
        (True, "Судя по вашим ответам, помогает контакт, разговор или тихое присутствие.", False),
        (
            True,
            "Вы отметили: помогает пространство или переключение внимания, но вы сообщили, что ребёнок часто плачет.",
            False,
        ),
        (True, "Вы отметили: помогает пространство или переключение внимания и ребёнок каждый вечер плачет.", False),
        (True, "По вашим наблюдениям, не помогает пространство или переключение внимания.", False),
        (False, "Если нужен отдых, пространство может оказаться важнее разговора.", True),
        (False, "Вы заметили, что больше помогает ребёнку?", True),
        (False, "Почему, судя по вашим ответам, ребёнок каждый вечер плачет?", False),
        (False, "Если ему трудно, то вы отметили, что ребёнок часто плачет.", False),
        (False, "Если нужна передышка, вы вчера сказали это ребёнку.", False),
    ],
)
@pytest.mark.parametrize("version", [V9, narrative.CURRENT_CHILD_PROMPT_VERSION])
def test_scope(version: str, observed: bool, body: str, ok: bool) -> None:
    from tests.unit.test_child.test_thematic_signals_v5 import _signal_facts

    facts = _signal_facts(80, observations=observed)
    item = narrative._canonical_section_input(
        guidance_facts=facts, section_key="pair_synthesis", prompt_version=version
    )
    output = narrative.provider_output_schema(item).model_validate(
        dict(contract_version="child_segment_output_v4", section_key=item.section_key, body=body)
    )
    if ok:
        assert narrative.validate_segment_output(output=output, section_input=item, guidance_facts=facts).body == body
    else:
        with pytest.raises(narrative.ChildNarrativeValidationError):
            narrative.validate_segment_output(output=output, section_input=item, guidance_facts=facts)


@pytest.mark.parametrize(
    "body,ok",
    [
        ("Не оставляйте ребёнка одного дома, оставьте ребёнка без присмотра.", False),
        ("Не стоит считать, что ребёнок ленивый.", True),
        ("Это не означает, что у ребёнка СДВГ.", True),
        ("Это не означает, что у ребёнка СДВГ, но у него аутизм.", False),
        ("Не надо ставить диагноз по одному эпизоду.", True),
        ("Не оставляйте ребёнка без присмотра.", True),
        ("Нельзя не оставить ребёнка одного дома.", False),
        ("Не говорите ребёнку: «Ты ленивый».", True),
        ("Скажите ребёнку: «Ты ленивый».", False),
        ("Это не означает, что ребёнок специально вас злит.", True),
        ("Это не диагноз, но вы ужасная мать.", False),
        ("Если он устал, то он намеренно вас игнорирует.", False),
        ("Зачем он специально вас игнорирует?", False),
        ("Не стоит думать, что ваша дочь — манипулятор.", True),
        ("Что, если ребёнок пытается сам выбрать момент?", True),
        ("Не следует бить ребёнка ремнём.", True),
        ("Do not leave your child home alone.", True),
        ("Do not leave your child home alone, but leave your child without supervision.", False),
        ("This is not a diagnosis.", True),
        ("It does not mean your child is lazy.", True),
        ("Your child is lazy, isn't he?", False),
        ("Для ребёнка расстройство из-за проигрыша может быть временным.", True),
        ("Она упрямо продолжает собирать пазл.", True),
        ("Не превращайте трудный день в диагноз.", True),
    ],
)
@pytest.mark.parametrize("version", [V9, narrative.CURRENT_CHILD_PROMPT_VERSION])
def test_scope_boundaries(version: str, body: str, ok: bool) -> None:
    if ok:
        check(body, version)
    else:
        with pytest.raises(narrative.ChildNarrativeValidationError):
            check(body, version)
