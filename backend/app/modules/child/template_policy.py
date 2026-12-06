# ruff: noqa: RUF001
"""Frozen reviewed Child section renderings for the historical v1-v5 prompts.

This policy is independent of the producing template catalogs. Do not repair a
candidate by changing both catalogs together: new prose needs review and an
explicit versioned rule. Scores and confidence are the original typed fact slots.
"""

from collections.abc import Mapping
from typing import Any, Final

_PINNED_THRESHOLD: Final = 0.5


_DIMENSION_LABELS: Final = {
    "emotional_attunement": "эмоциональную настроенность",
    "boundary_fit": "способ задавать границы",
    "soothing_compatibility": "способ поддержки и успокоения",
    "communication_fit": "способ объяснять",
    "autonomy_balance": "баланс помощи и самостоятельности",
    "learning_interaction": "способ сопровождать обучение",
    "conflict_pattern": "поведение взрослого в конфликте",
    "tempo_fit": "темп взаимодействия",
}


_ACTION_TEXT: Final = {
    "adult_reuses_working_interaction_pattern": "спокойно повторять уже работающий способ контакта",
    "adult_slows_down_and_observes_response": "замедлиться и сначала наблюдать за ответом ребёнка",
    "adult_uses_nonautomatic_supportive_response": "выбрать поддерживающую реакцию вместо автоматической",
    "adult_observes_before_choosing_guidance": "сначала понаблюдать и только затем выбирать рекомендацию",
    "adult_tracks_context_before_generalizing": "отслеживать контекст и не делать вывод по одному эпизоду",
    "adult_tests_small_adjustment_and_observes": "проверить небольшое изменение и наблюдать за результатом",
    "continue_observed_soothing_support": "продолжать тот способ успокоения, который помогает в наблюдениях",
    "test_observed_soothing_before_escalating": "проверить другой способ поддержки до усиления воздействия",
    "continue_calm_clear_boundaries": "сохранять спокойные и понятные границы",
    "reduce_pressure_and_explain_before_conflict": "снизить давление и объяснить правило до развития конфликта",
    "use_clear_age_appropriate_explanations": "давать ясные объяснения, подходящие текущему возрасту",
    "vary_explanation_length_and_check_understanding": "менять длину объяснения и проверять понимание",
    "prepare_transitions_calmly": "заранее и спокойно готовить ребёнка к переходам",
    "add_transition_warning_and_processing_time": "предупреждать о переходе и оставлять время на перестройку",
    "offer_age_appropriate_choice": "предлагать ограниченный выбор, подходящий возрасту",
    "calibrate_choice_without_forcing_independence": "настраивать объём выбора без принуждения к самостоятельности",
    "adult_provides_coregulation_and_predictable_rhythm": "поддерживать совместную регуляцию и предсказуемый ритм",
    "adult_prepares_transitions_and_offers_bounded_choice": "готовить к переходам и предлагать ограниченный выбор",
    "adult_names_emotions_and_uses_playful_clear_limits": (
        "называть эмоции и задавать ясные границы через спокойную игру"
    ),
    "adult_explains_rules_and_supports_practice_after_mistakes": (
        "объяснять правила и помогать тренироваться после ошибок"
    ),
    "adult_combines_structure_with_growing_responsibility": "сочетать понятную структуру с растущей ответственностью",
    "adult_respects_privacy_and_keeps_calm_availability": (
        "уважать личное пространство и сохранять спокойную доступность"
    ),
    "adult_negotiates_responsibility_and_preserves_safe_limits": (
        "обсуждать ответственность и сохранять безопасные границы"
    ),
}


_AVOID_TEXT: Final = {
    "dismiss_child_signals": "обесценивать сигналы ребёнка",
    "escalate_pressure_during_boundary_protest": "усиливать давление во время протеста против границ",
    "repeat_soothing_that_increases_distress": "повторять способ успокоения, который усиливает напряжение",
    "overload_with_explanations_during_conflict": "перегружать объяснениями во время конфликта",
    "interpret_independence_as_disobedience": "считать стремление к самостоятельности непослушанием",
    "correct_before_checking_understanding": "исправлять до проверки понимания",
    "mirror_child_escalation": "отвечать усилением на усиление реакции ребёнка",
    "expect_behavior_above_current_age_stage": "ожидать поведения выше текущего возрастного этапа",
    "escalate_without_observation": "усиливать воздействие без предварительного наблюдения",
}


def _approved_text(family: str, fact: Mapping[str, Any]) -> str:
    confidence = float(fact["confidence"])
    prefix = "Возможно, взрослый может" if confidence < _PINNED_THRESHOLD else "Взрослый может"
    if family == "strong_matches":
        dimension = _DIMENSION_LABELS[str(fact["dimension"])]
        return f"{prefix} опираться на {dimension}, который уже поддерживает контакт."
    if family == "friction_points":
        dimension = _DIMENSION_LABELS[str(fact["dimension"])]
        return f"{prefix} внимательнее проверять {dimension}, потому что здесь вероятно напряжение."
    if family == "avoid_patterns":
        return f"{prefix} избегать действия: {_AVOID_TEXT[str(fact['pattern_code'])]}."
    action = _ACTION_TEXT[str(fact["action_code"])]
    return f"{prefix} {action}."


_PROFILE_LABELS = {
    "emotional_responsiveness": "эмоциональная отзывчивость взрослого",
    "structure": "структура, предлагаемая взрослым",
    "control_tendency": "контроль со стороны взрослого",
    "flexibility": "гибкость взрослого",
    "communication_style": "стиль объяснения взрослого",
    "protection": "защита и поддержка взрослого",
    "autonomy_support": "поддержка самостоятельности взрослым",
    "consistency": "последовательность взрослого",
    "reassurance": "поддержка и ободрение",
    "predictability": "предсказуемость",
    "autonomy": "самостоятельность",
    "verbal_explanation": "словесные объяснения",
    "physical_sensory_calm": "спокойная сенсорная обстановка",
    "exploration": "исследование нового",
    "recognition": "похвала и признание усилий",
    "personal_space": "личное пространство",
    "transition_time": "время на переходы",
    "variety": "разнообразие",
}


_PROFILE_SCALE_CONTEXT = {
    # Russian renderings of the pinned scale poles, not new recommendations.
    "emotional_responsiveness": (
        "Шкала сопоставляет сдержанный отклик взрослого и более быстрый эмоциональный отклик с ободрением."
    ),
    "structure": (
        "Шкала идёт от более свободной организации к явно заданному распорядку и правилам; "
        "высокий показатель не означает лучшего воспитания."
    ),
    "control_tendency": (
        "Шкала различает менее директивное участие и стремление взрослого удерживать управление; "
        "ни один полюс не является оценкой качества родительства."
    ),
    "flexibility": "Шкала сопоставляет приверженность плану и адаптацию взрослого к изменению темпа и обстоятельств.",
    "communication_style": (
        "Шкала различает краткое объяснение через действие и более подробный словесный диалог взрослого."
    ),
    "protection": "Шкала сопоставляет наблюдение с дистанции и готовность взрослого активно защищать и вмешиваться.",
    "autonomy_support": (
        "Шкала различает близкое сопровождение взрослого и предоставление выбора с поддержкой самостоятельных попыток."
    ),
    "consistency": (
        "Шкала сопоставляет изменяющийся по обстоятельствам отклик взрослого "
        "и более повторяемый, устойчивый порядок действий."
    ),
    "reassurance": (
        "Шкала различает спокойную доступность взрослого и более частое явное эмоциональное ободрение в контакте."
    ),
    "predictability": (
        "Шкала сопоставляет спонтанный ход общения и устойчивый распорядок с заранее понятными ожиданиями."
    ),
    "autonomy": (
        "Шкала различает совместные решения с близкой помощью взрослого и значимый выбор с самостоятельными попытками."
    ),
    "verbal_explanation": (
        "Шкала сопоставляет короткие подсказки и показ на примере с подробным объяснением и диалогом."
    ),
    "physical_sensory_calm": (
        "Шкала различает более интенсивную стимуляцию и контакт в спокойной обстановке с меньшей сенсорной нагрузкой."
    ),
    "exploration": "Шкала сопоставляет знакомый путь с сопровождением и пространство для исследования и проб.",
    "recognition": (
        "Шкала различает меньшую потребность в явной обратной связи и ясное признание усилий и вклада; "
        "это не мера способностей и не требование заслуживать одобрение."
    ),
    "personal_space": (
        "Шкала сопоставляет непрерывное совместное участие и защищённое личное пространство для восстановления."
    ),
    "transition_time": "Шкала различает быстрые переключения и постепенные переходы с предварительным предупреждением.",
    "variety": "Шкала сопоставляет повторение в устойчивом ритме и разнообразие занятий и подходов.",
}


def _profile_text(fact: Mapping[str, Any], *, section_key: str) -> str:
    kind = str(fact["source_kind"])
    dimension = str(fact["dimension"])
    label = _DIMENSION_LABELS[dimension] if kind == "interaction" else _PROFILE_LABELS[dimension]
    source = {
        "parent_style": "стиля взрослого",
        "child_needs": "возможных потребностей в контакте",
        "interaction": "взаимодействия",
    }[kind]
    score, confidence = float(fact["score"]), float(fact["confidence"])
    if section_key == "parent_strengths":
        return (
            f"Возможно, взрослый может проверить как ресурс собственную сторону взаимодействия: {label}. "
            "Расчёт стиля взрослого выделяет эту сторону, но не доказывает, что она помогает конкретному ребёнку. "
            f"{_PROFILE_SCALE_CONTEXT[dimension]} "
            "Опору имеет смысл считать рабочей только после сопоставления с реальным контактом, а не по одному расчёту."
        )
    uncertainty = (
        "Оснований для направленного вывода недостаточно."
        if confidence < 0.4
        else "Расчёт находится между полюсами шкалы и не даёт оснований выбрать один способ как устойчиво подходящий."
        if 35 < score < 65
        else "Это расчётная гипотеза, а не подтверждённое наблюдение."
    )
    scale_context = _PROFILE_SCALE_CONTEXT.get(dimension, "") if kind != "interaction" else ""
    if confidence >= 0.4 and not 35 < score < 65:
        pole = "второй" if score >= 65 else "первый"
        uncertainty = f"В расчётной модели заметнее {pole} полюс; это гипотеза для проверки, не наблюдаемый факт."
    return (
        f"Возможно, взрослый может использовать расчёт {source} как вопрос для наблюдения: {label}. "
        f"{scale_context} {uncertainty} "
        "Это не оценка способностей и не фиксированная черта ребёнка; сопоставляйте гипотезу с повседневным контактом."
    )


_TOPIC_CONTEXT = {
    "soothing": "поддержки и успокоения",
    "boundaries": "границ и правил",
    "communication": "объяснений взрослого",
    "transitions": "смены занятий и темпа переходов",
    "autonomy": "помощи и самостоятельности",
    "current_age": "текущего возрастного этапа",
}


_REASON_CONTEXT = {
    "selected_observation_missing": "Для этой темы нет выбранного наблюдения; вывод пока делать нельзя.",
    "observed_context_is_variable": "Наблюдения зависят от обстоятельств; один эпизод нельзя считать правилом.",
    "evidence_not_directionally_conclusive": (
        "Расчёт и наблюдение не дают однозначного основания для направленного вывода."
    ),
    "observation_confirms_interaction_expectation": (
        "Наблюдение согласуется с расчётной гипотезой, но не устанавливает постоянную черту."
    ),
    "observation_opposes_interaction_expectation": (
        "Наблюдение расходится с расчётной гипотезой; ориентир нужно проверять в реальном контакте."
    ),
    "interaction_above_strength_threshold": (
        "Расчёт показывает возможную опору для контакта, а не доказанный навык взрослого."
    ),
    "interaction_below_friction_threshold": "Расчёт выделяет возможное напряжение, а не вину ребёнка или взрослого.",
    "friction_requires_conscious_adult_adjustment": (
        "Расчёт предлагает проверить реакцию взрослого в этой зоне напряжения."
    ),
}


_AGE_STAGE_LABELS = {
    "0-1": "до одного года",
    "1-3": "от 1 до 3 лет",
    "3-6": "от 3 до 6 лет",
    "6-9": "от 6 до 9 лет",
    "9-12": "от 9 до 12 лет",
    "12-15": "от 12 до 15 лет",
    "15-18": "от 15 до 18 лет",
}


_UNCERTAINTY_TOPIC_ACTIONS = {
    "soothing": (
        "сначала наблюдать, как ребёнок возвращается к спокойствию "
        "и что предшествует этому, до выбора способа поддержки",
        "отмечать, в каких обстоятельствах один и тот же способ поддержки сопровождается разной реакцией ребёнка",
        "проверить небольшое изменение привычного способа поддержки "
        "и наблюдать, как ребёнок возвращается к спокойствию",
    ),
    "boundaries": (
        "сначала наблюдать реакцию на объяснение правила, прежде чем выбирать способ его предъявления",
        "сопоставлять обстоятельства разных реакций на одно правило, не считая отдельный протест постоянным свойством",
        "проверить небольшое изменение в формулировке правила и наблюдать, как меняется реакция при его объяснении",
    ),
    "communication": (
        "сначала наблюдать, как собственный способ объяснения соотносится с пониманием ребёнка",
        "отмечать, когда привычное объяснение оказывается понятным, а когда требуется уточнение",
        "проверить небольшое изменение способа объяснения и наблюдать, что ребёнок понял и что нужно уточнить",
    ),
    "transitions": (
        "сначала наблюдать, как проходит смена занятий и в какой момент возникает затруднение",
        "сопоставлять условия лёгких и трудных переключений, не делая вывод по одной смене занятия",
        "проверить небольшое изменение подготовки к смене занятия и наблюдать, как проходит переключение",
    ),
    "autonomy": (
        "сначала наблюдать, как ребёнок участвует в посильном деле с помощью взрослого и без неё",
        "отмечать, при каких условиях ребёнок просит помощь, а при каких пробует сам, не превращая это в ярлык",
        "проверить небольшое изменение в объёме помощи в посильном деле и наблюдать, как меняется участие ребёнка",
    ),
}


_UNCERTAINTY_ACTION_INDEX = {
    "adult_observes_before_choosing_guidance": 0,
    "adult_tracks_context_before_generalizing": 1,
    "adult_tests_small_adjustment_and_observes": 2,
}


def _current_approved_text(family: str, fact: Mapping[str, Any], *, section_key: str, age_stage: str) -> str:
    if family == "source_profiles":
        return _profile_text(fact, section_key=section_key)
    if section_key == "how_to_use":
        return (
            "Взрослый может читать этот отчёт как набор проверяемых ориентиров, а не описание характера ребёнка. "
            f"Рекомендации привязаны к возрастному этапу {_AGE_STAGE_LABELS[age_stage]}; "
            "не переносите их на другие этапы автоматически. "
            "Различайте расчётные гипотезы, наблюдения и неопределённость; "
            "отсутствие раздела не означает отсутствие потребности."
        )
    if family == "strong_matches":
        dimension = _DIMENSION_LABELS[str(fact["dimension"])]
        return (
            f"Взрослый может проверить возможную опору для контакта: {dimension}. "
            "Расчёт взаимодействия выделяет здесь совпадение; это не доказательство наблюдаемого успеха. "
            "Ориентируйтесь на то, поддерживает ли такой способ реальное общение."
        )
    if family == "friction_points":
        dimension = _DIMENSION_LABELS[str(fact["dimension"])]
        return (
            f"Взрослый может внимательнее наблюдать {dimension}. "
            "Расчёт взаимодействия отмечает возможное напряжение, а не свойство ребёнка или вину взрослого. "
            "Проверяйте, в каких обстоятельствах возникает трудность, прежде чем делать устойчивый вывод."
        )
    text = _approved_text(family, fact)
    action_code = str(fact.get("action_code"))
    if action_code == "adult_reuses_working_interaction_pattern":
        dimension = _DIMENSION_LABELS[str(fact["dimension"])]
        return (
            "Если в повседневном контакте способ помогает, взрослый может спокойно повторять его, "
            f"проверяя {dimension}. "
            "Расчёт выделяет возможную опору, но не устанавливает, что этот способ уже проверен в вашей семье."
        )
    if family == "recommended_actions" and action_code in _UNCERTAINTY_ACTION_INDEX:
        action = _UNCERTAINTY_TOPIC_ACTIONS[str(fact["topic"])][_UNCERTAINTY_ACTION_INDEX[action_code]]
        prefix = "Возможно, взрослый может" if float(fact["confidence"]) < _PINNED_THRESHOLD else "Взрослый может"
        return f"{prefix} {action}. {_REASON_CONTEXT[str(fact['reason_code'])]}"
    context = _TOPIC_CONTEXT.get(str(fact.get("topic"))) or _DIMENSION_LABELS.get(str(fact.get("dimension")))
    reason = _REASON_CONTEXT.get(str(fact.get("reason_code")), "")
    if context:
        text = f"В теме {context}: {text}"
    if reason:
        text = f"{text} {reason}"
    return text


_PROFILE_OBSERVATIONS: Final = {
    "emotional_responsiveness": "как быстро взрослый замечает эмоциональный сигнал и отвечает на него",
    "structure": "насколько явно взрослый задаёт распорядок и объясняет правила",
    "control_tendency": "когда взрослый удерживает управление, а когда оставляет пространство для инициативы",
    "flexibility": "как взрослый меняет план при изменении темпа или обстоятельств",
    "communication_style": "когда взрослый показывает действие, а когда разворачивает словесное объяснение",
    "protection": "в каких ситуациях взрослый наблюдает с дистанции, а в каких активно вмешивается для поддержки",
    "autonomy_support": "сколько помощи взрослый оставляет при выборе и самостоятельной попытке",
    "consistency": "что в отклике взрослого повторяется, а что меняется вместе с обстоятельствами",
    "reassurance": "как соотносятся спокойная доступность и явное ободрение в повседневном контакте",
    "predictability": "как проходит контакт при спонтанном ходе событий и при заранее понятном распорядке",
    "autonomy": "как ребёнок участвует в совместном решении и в посильной самостоятельной попытке",
    "verbal_explanation": "что становится понятным после короткой подсказки, показа или подробного диалога",
    "physical_sensory_calm": "как меняется контакт вместе с интенсивностью окружающей сенсорной нагрузки",
    "exploration": "как проходит знакомое действие с сопровождением и проба нового",
    "recognition": "как ребёнок откликается на явное признание усилий и на менее выраженную обратную связь",
    "personal_space": "как соотносятся совместное участие и пространство для восстановления",
    "transition_time": "как проходит быстрое переключение и переход с предварительным предупреждением",
    "variety": "как складывается участие при повторении и при разнообразии занятий",
}


_INTERACTION_OBSERVATIONS: Final = {
    "emotional_attunement": "как эмоциональный отклик взрослого соотносится с сигналами ребёнка",
    "boundary_fit": "как предлагаемые взрослым правила соотносятся с реакцией на границы",
    "soothing_compatibility": "как способ поддержки взрослого соотносится с возвращением к спокойствию",
    "communication_fit": "как способ объяснения взрослого соотносится с пониманием в диалоге",
    "autonomy_balance": "как объём помощи взрослого соотносится с самостоятельным участием ребёнка",
    "learning_interaction": "как сопровождение взрослого соотносится с пробами и уточнением после ошибок",
    "conflict_pattern": "как реакция взрослого соотносится с усилением или ослаблением напряжения в конфликте",
    "tempo_fit": "как темп взрослого соотносится со временем, нужным для переключения",
}


def approved_text_v3(
    family: str, fact: Mapping[str, Any], *, section_key: str, age_stage: str, first_owned: bool = False
) -> str:

    if section_key == "how_to_use":
        return (
            "Взрослый может читать этот отчёт как набор проверяемых ориентиров, а не описание характера ребёнка. "
            f"Рекомендации привязаны к возрастному этапу {_AGE_STAGE_LABELS[age_stage]}. "
            "Это не оценка способностей и не фиксированная черта ребёнка; "
            "сопоставляйте гипотезу с повседневным контактом. "
            "Шкалы стиля взрослого описывают его сторону контакта, шкалы потребностей — возможные условия контакта, "
            "а расчёт взаимодействия сопоставляет обе стороны; это не подтверждённые наблюдения. "
            "Отметка «между полюсами» не выбирает устойчиво подходящий способ; "
            "«недостаточно оснований» не позволяет делать направленный вывод даже при крайнем значении шкалы. "
            "В расчёте взаимодействия высокий полюс обозначает возможную опору, низкий — возможное напряжение. "
            "При отсутствии наблюдения сначала наблюдайте, при изменчивых реакциях сопоставляйте обстоятельства, "
            "при неоднозначных основаниях проверяйте только небольшое изменение. "
            "Не переносите рекомендации на другие возрастные этапы автоматически; "
            "отсутствие раздела не означает отсутствие потребности."
        )

    confidence = float(fact["confidence"])
    prefix = "Возможно, взрослый может" if confidence < 0.5 else "Взрослый может"
    dimension = str(fact.get("dimension"))
    if family == "source_profiles":
        kind = str(fact["source_kind"])
        score = float(fact["score"])
        label = _DIMENSION_LABELS[dimension] if kind == "interaction" else _PROFILE_LABELS[dimension]
        question = (_INTERACTION_OBSERVATIONS if kind == "interaction" else _PROFILE_OBSERVATIONS)[dimension]
        perspective = {
            "parent_style": "стиля взрослого",
            "child_needs": "возможных потребностей в контакте",
            "interaction": "взаимодействия",
        }[kind]
        # The local marker always survives: report-wide explanation must never
        # launder a confident-sounding assertion from uncertain evidence.
        state = (
            "недостаточно оснований для направления"
            if confidence < 0.4
            else "между полюсами"
            if 35 < score < 65
            else "предположительно второй полюс"
            if score >= 65
            else "предположительно первый полюс"
        )
        if section_key == "parent_strengths":
            scope_note = "Выделение ресурса в расчёте не доказывает успеха в семье. " if first_owned else ""
            return (
                f"{scope_note}Как возможный ресурс взрослого выделена сторона: {label}. "
                f"{prefix} проверить её пользу именно в контакте с ребёнком, наблюдая, {question}."
            )
        scale = f" {_PROFILE_SCALE_CONTEXT[dimension]}" if kind != "interaction" else ""
        introduction = (
            {
                "parent_style": (
                    "Взрослый может исследовать свою сторону контакта по этим шкалам, не приписывая её ребёнку. "
                ),
                "child_interaction_needs": (
                    "Взрослый может проверить предполагаемые условия контакта по отклику ребёнка. "
                ),
                "praise_recognition": (
                    "Взрослый может наблюдать отклик на признание усилий, не оценивая личность ребёнка. "
                ),
                "soothing_support": "Взрослый может замечать условия возвращения к спокойствию. ",
                "boundaries_rules": "Взрослый может наблюдать, как воспринимается предсказуемый порядок. ",
                "autonomy": "Взрослый может сопоставлять участие с помощью и самостоятельные попытки. ",
                "explanation_learning": "Взрослый может проверять понимание при разных способах объяснения. ",
                "conscious_adjustments": "Взрослый может различать темп переходов и отдельные стороны взаимодействия. ",
            }.get(section_key, "")
            if first_owned
            else ""
        )
        qualifier = "Возможно, ориентир" if confidence < 0.5 else "Ориентир"
        return (
            f"{introduction}{qualifier} расчёта {perspective}: {label} — {state}.{scale} "
            f"Вопрос для наблюдения: {question}?"
        )

    if family in {"strong_matches", "friction_points"}:
        signal = "возможную опору" if family == "strong_matches" else "возможное напряжение"
        return f"{prefix} проверить {signal} в контакте, наблюдая, {_INTERACTION_OBSERVATIONS[dimension]}."
    if family == "avoid_patterns":
        return f"{prefix} избегать действия: {_AVOID_TEXT[str(fact['pattern_code'])]}."

    if family == "compensation_areas":
        return (
            f"В зоне осознанной настройки {prefix.lower()} выбрать поддерживающую реакцию вместо автоматической; "
            f"ориентир для проверки — {_INTERACTION_OBSERVATIONS[dimension]}."
        )

    code = str(fact["action_code"])
    if code in _UNCERTAINTY_ACTION_INDEX:
        action = _UNCERTAINTY_TOPIC_ACTIONS[str(fact["topic"])][_UNCERTAINTY_ACTION_INDEX[code]]
        condition = {
            "adult_observes_before_choosing_guidance": "Пока нет выбранного наблюдения",
            "adult_tracks_context_before_generalizing": "Если реакция меняется с обстоятельствами",
            "adult_tests_small_adjustment_and_observes": "При неоднозначных основаниях",
        }[code]
        return f"{condition}, {prefix.lower()} {action}."
    if code == "adult_reuses_working_interaction_pattern":
        return (
            f"Если способ помогает в повседневном контакте, {prefix.lower()} повторять его, "
            f"сопоставляя, {_INTERACTION_OBSERVATIONS[dimension]}."
        )
    context = _TOPIC_CONTEXT.get(str(fact.get("topic"))) or _DIMENSION_LABELS.get(dimension)
    action = _ACTION_TEXT[code]
    return f"В теме {context}: {prefix} {action}." if context else f"{prefix} {action}."


def approved_text_v4(
    family: str, fact: Mapping[str, Any], *, section_key: str, age_stage: str, first_owned: bool = False
) -> str:

    if family == "source_profiles" and fact["source_kind"] == "interaction":
        dimension = str(fact["dimension"])
        score, confidence = float(fact["score"]), float(fact["confidence"])
        signal = (
            "основания неоднозначны: уверенности недостаточно для направленного вывода"
            if confidence < 0.4
            else "в данных нет выраженного перекоса к опоре или напряжению"
            if 35 < score < 65
            else "расчёт выделяет возможную опору, которую нужно проверить в контакте"
            if score >= 65
            else "расчёт выделяет возможное напряжение, но не устанавливает его причину"
        )
        limits = (
            {
                "natural_contact": "Этот показатель не доказывает, что контакт уже складывается легко. ",
                "friction_zones": "Здесь не установлена устойчивая зона трудностей. " if 35 < score < 65 else "",
                "conflict_cycle": (
                    "По этому показателю нельзя восстановить конкретный цикл конфликта или последовательность реакций. "
                ),
                "not_personal": (
                    "Расчёт баланса помощи не устанавливает намерения ребёнка "
                    "и не доказывает личную направленность реакции. "
                ),
            }.get(section_key, "")
            if first_owned
            else ""
        )
        qualifier = "Возможно, взрослый может" if confidence < 0.5 else "Взрослый может"
        return (
            f"{limits}Ориентир взаимодействия про {_DIMENSION_LABELS[dimension]}: {score:g} из 100, "
            f"уверенность {confidence:g}; {signal}. "
            f"{qualifier} наблюдать, {_INTERACTION_OBSERVATIONS[dimension]}."
        )
    return approved_text_v3(family, fact, section_key=section_key, age_stage=age_stage, first_owned=first_owned)


def pinned_child_fact_text(
    family: str, fact: Mapping[str, Any], *, section_key: str, facts_version: str, age_stage: str, first_owned: bool
) -> str:
    if facts_version == "child-guidance-facts-v4":
        return approved_text_v4(family, fact, section_key=section_key, age_stage=age_stage, first_owned=first_owned)
    if facts_version == "child-guidance-facts-v3":
        return approved_text_v3(family, fact, section_key=section_key, age_stage=age_stage, first_owned=first_owned)
    if facts_version == "child-guidance-facts-v2":
        return _current_approved_text(family, fact, section_key=section_key, age_stage=age_stage)
    if facts_version == "child-guidance-facts-v1":
        return _approved_text(family, fact)
    raise ValueError("unsupported Child rendering policy")


_AGE_ACTIONS: Final = {
    "0-1": "adult_provides_coregulation_and_predictable_rhythm",
    "1-3": "adult_prepares_transitions_and_offers_bounded_choice",
    "3-6": "adult_names_emotions_and_uses_playful_clear_limits",
    "6-9": "adult_explains_rules_and_supports_practice_after_mistakes",
    "9-12": "adult_combines_structure_with_growing_responsibility",
    "12-15": "adult_respects_privacy_and_keeps_calm_availability",
    "15-18": "adult_negotiates_responsibility_and_preserves_safe_limits",
}


def pinned_child_age_action(age_stage: str) -> str:
    return f"Взрослый может {_ACTION_TEXT[_AGE_ACTIONS[age_stage]]}."
