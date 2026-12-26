import pytest

from app.modules.astrotype_v2 import outline as o

EXPECTED = (
    ("core", "Ядро вашей личности"),
    ("impression", "Каким вас видят и какой вы внутри"),
    ("perception", "Как вы воспринимаете мир и мыслите"),
    ("emotions", "Ваши эмоции и переживания"),
    ("desires", "Чего вы на самом деле хотите"),
    ("action", "Как вы принимаете решения и действуете"),
    ("closeness", "Близость, доверие и уязвимость"),
    ("conflict", "Ваши внутренние противоречия"),
    ("blindspots", "Что вы можете не замечать в себе"),  # noqa: RUF001 — CHAPTERS.md
    ("potential", "Ваши сильные стороны и нереализованный потенциал"),
)


def test_e29_05_01_catalog() -> None:
    assert o.SECTION_ORDER == [
        "core_pattern",
        "perception_and_mind",
        "emotional_regulation",
        "agency_and_desire",
        "relationships_and_intimacy",
        "growth_vector",
    ]
    o.validate_self_catalog(EXPECTED)
    for wrong in (
        EXPECTED[::-1],
        EXPECTED[:-1],
        EXPECTED + EXPECTED[:1],
        (("unknown", EXPECTED[0][1]), *EXPECTED[1:]),
        (("core", "changed"), *EXPECTED[1:]),
    ):
        with pytest.raises(ValueError):
            o.validate_self_catalog(wrong)


def test_e29_05_02_core() -> None:
    from app.modules.astrotype_v2.interval_admission import Admission

    sent: list[dict[str, object]] = []
    weak = Admission(
        {"Moon.sign": "Leo", "Moon.house": 2, "Moon.longitude": 121.0, "fire.share": 0.5}, {"private": True}
    )
    result = o.start_self_outline(weak, sent.append)
    assert result.calculation is weak and result.reason == "birth_time_insufficient_core" and not sent
    strong = Admission(weak.claims | {"Mars.sign": "Pisces"}, weak.snapshot)
    assert o.start_self_outline(strong, sent.append).reason is None
    assert sent == [strong.claims] and sent[0] is not strong.claims


def test_e29_05_03_owner() -> None:
    shared = ("Moon.sign",)
    step = o.SelfIdea("trial_recording", "step", shared)
    assert o.assign_self_ideas((step,)) == {"action": (step,)}
    others = tuple(
        o.SelfIdea(name, role, shared)
        for name, role in [("audience", "cue"), ("anxiety", "feeling"), ("recognition", "value")]
    )
    assert set(o.assign_self_ideas((*others, step))) == {"perception", "emotions", "desires", "action"}
    with pytest.raises(ValueError):
        o.assign_self_ideas((step, o.SelfIdea(" TRIAL_RECORDING ", "cue", shared)))
    with pytest.raises(ValueError):
        o.assign_self_ideas((o.SelfIdea("extra", "development", shared),))
