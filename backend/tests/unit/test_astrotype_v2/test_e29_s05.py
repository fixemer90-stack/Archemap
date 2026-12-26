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
