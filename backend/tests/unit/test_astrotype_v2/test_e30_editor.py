# ruff: noqa: RUF001
from uuid import uuid4

import pytest
from tests.unit.test_astrotype_v2.test_e29_s06 import facts
from tests.unit.test_astrotype_v2.test_e30_s01 import portrait

from app.modules.astrotype_v2 import self_editor as ed
from app.modules.astrotype_v2.llm_segments import accept_self
from app.modules.astrotype_v2.segment_inputs import self_packet


def manuscript() -> ed.Manuscript:
    packet = self_packet(uuid4(), facts(), ("Moon.house",))
    accepted = accept_self(packet, portrait(packet), prompt="self_chapter_v3_portrait")
    bodies = {key: f"Возможно, вам хочется тишины. Вариант {i}." for i, key in enumerate(accepted.plan.keys)}
    bodies["action"] = "Сначала выбор. Затем шаг.  \n\nЕщё шаг. ААА"
    return ed.Manuscript.freeze(uuid4(), accepted, bodies)


def change(before: str, after: str, key: str = "action") -> ed.Change:
    return ed.Change(key=key, before=before, after=after)


def test_original_offsets() -> None:
    source = manuscript()
    patch = ed.Edit(
        version="self_edit_v1",
        changes=[change("выбор", "Затем"), change("Затем", "Потом"), change("тишины", " времени ", "desires")],
    )
    result = source.apply(patch, source.digest)
    assert result["action"] == "Сначала Затем. Потом шаг.  \n\nЕщё шаг. ААА"
    assert "  времени ." in result["desires"]
    assert result["potential"] == dict(source.bodies)["potential"]
    assert source.apply(ed.Edit(version="self_edit_v1", changes=[]), source.digest) == dict(source.bodies)
    with pytest.raises(ValueError):
        source.apply(patch, manuscript().digest)


@pytest.mark.parametrize(
    "bad",
    [
        change("шаг", "ш"),
        change("АА", "а"),
        change("выбор.", "другое"),
        change("шаг", "ш", "extra"),
        change("нет", "слово"),
        change("Затем", "Луна (f1)"),
        change("Затем", "\x00"),
        change("Затем", "Солнце в Овне."),
    ],
)
def test_atomic_failure(bad: ed.Change) -> None:
    source = manuscript()
    before = dict(source.bodies)
    with pytest.raises(ValueError):
        source.apply(ed.Edit(version="self_edit_v1", changes=[change("выбор", "путь"), bad]), source.digest)
    assert dict(source.bodies) == before
