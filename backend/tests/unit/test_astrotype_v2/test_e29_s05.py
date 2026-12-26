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


def ideas() -> tuple[o.SelfIdea, ...]:
    return (
        o.SelfIdea("connection", "pattern", ("Moon.sign", "Mars.sign")),
        o.SelfIdea("entry", "contact", ("Ascendant.sign",)),
        *(
            o.SelfIdea(name, role, ("Moon.sign",), ("Sun.sign",))
            for name, role in [
                ("detail", "cue"),
                ("fear", "feeling"),
                ("recognition", "value"),
                ("record", "step"),
                ("ask", "trust"),
                ("pull", "tension"),
                ("impact", "side_effect"),
                ("skill", "application"),
            ]
        ),
    )


def test_e29_05_04_insufficient() -> None:
    claims: dict[str, object] = {"Moon.sign": "Leo", "Mars.sign": "Pisces", "Sun.sign": "Gemini"}
    limited = o.plan_self(claims, ideas())
    assert limited.missing == ("impression",) and not limited.complete
    assert limited.chapters[1].excluded == (("Ascendant.sign", "not_admitted"),)
    assert limited.chapters[1].reason == "insufficient_material" and not limited.chapters[1].ideas
    assert limited.chapters[2].ideas[0].counter == ("Sun.sign",)
    alt = o.SelfIdea("questions", "contact", ("Mars.sign",))
    recovered = o.plan_self(claims, (*ideas(), alt))
    assert recovered.complete and recovered.chapters[1].ideas == (alt,)
    assert not o.plan_self(claims, ideas()[:-1]).complete
    assert not o.plan_self(claims, (o.SelfIdea("weak", "pattern", ("Moon.sign",)), *ideas()[1:], alt)).complete


def test_e29_05_05_freeze() -> None:
    import json
    import subprocess
    import sys

    claims: dict[str, object] = {"Moon.sign": "Leo", "Mars.sign": "Pisces", "Ascendant.sign": "Aries"}
    plan = o.plan_self(claims, ideas())
    blob = plan.freeze()
    code = """import sys
from app.modules.astrotype_v2.outline import restore_self_outline
p=restore_self_outline(sys.stdin.buffer.read())
assert p.progress(dict.fromkeys(p.keys,'ready')|{'action':'failed'})==(9,10)
sys.stdout.buffer.write(p.freeze())"""
    result = subprocess.run([sys.executable, "-c", code], input=blob, capture_output=True, check=True, timeout=30)  # noqa: S603
    assert result.stdout == blob and o.restore_self_outline(result.stdout) == plan
    assert plan.keys == tuple(key for key, _ in EXPECTED)
    assert plan.progress({"action": "failed"}) == (0, 10)
    with pytest.raises(ValueError):
        plan.progress({"other": "ready"})
    with pytest.raises(ValueError):
        o.plan_self(claims, ideas()[:-1]).freeze()
    for key, value in [("version", "other"), ("chapters", json.loads(blob)["chapters"][:-1])]:
        with pytest.raises(ValueError):
            o.restore_self_outline(json.dumps(json.loads(blob) | {key: value}).encode())


def test_e29_05_05_contrast() -> None:
    from datetime import date, time
    from uuid import UUID

    from app.chart_engine import ephemeris
    from workers.tasks.astrotype_v2 import _RevisionChartInput, prepare_self_v3_evidence

    if not ephemeris._HAS_SWISSEPH or ephemeris.strict_engine_version() != "2.10.03":
        pytest.skip("Pinned Swiss backend required")
    from dataclasses import replace

    sources = ("Mercury", "Moon", "Venus", "Mars", "Venus", "Saturn", "Sun", "Jupiter")
    proposed = (
        *ideas()[:2],
        *(
            replace(item, support=(body + ".sign",), counter=())
            for item, body in zip(ideas()[2:], sources, strict=True)
        ),
    )
    for day in (date(2000, 1, 1), date(2024, 11, 3)):
        for clock in (time(8), None):
            profile = _RevisionChartInput(
                UUID(int=1), day, clock, "exact" if clock else "unknown", "synthetic", 40.7, -74.0, "America/New_York"
            )
            admitted = prepare_self_v3_evidence(profile, zone_version="test", accepts_core=o.accepts_self_core)
            plan = o.plan_self(admitted.claims, proposed)
            if clock:
                assert o.restore_self_outline(plan.freeze()) == plan
            else:
                assert "Ascendant.sign" not in admitted.claims
                assert plan.missing == (
                    ("impression",) if day.year == 2000 else ("core", "impression", "emotions", "action")
                )
                assert all(row.excluded for row in plan.chapters if row.reason)
                with pytest.raises(ValueError):
                    plan.freeze()
