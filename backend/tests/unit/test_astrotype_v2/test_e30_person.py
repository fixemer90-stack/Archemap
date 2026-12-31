# Russian public labels.
# ruff: noqa: RUF001
import json
from uuid import uuid4

from tests.unit.test_astrotype_v2.test_e29_s06 import facts

from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.llm_segments import SelfRequest
from app.modules.astrotype_v2.segment_inputs import self_packet


def test_person_reserves_authors_and_editor_on_plan_retry() -> None:
    from datetime import UTC, datetime

    from app.modules.astrotype_v2 import models as m
    from app.modules.astrotype_v2.self_jobs import _reserved

    edition = m.SelfEditionV3(plan=[key for part in five.PARTS for key in five.keys(part)])
    job = m.SelfJobV3(policy={"prompt": five.PERSON, "calls": 9})
    history = [m.SelfAttemptV3(chapter_key=k, intent_at=datetime.now(UTC)) for k in ("research", "person", "")]
    assert _reserved(edition, job, history, "")
    job.policy = {**job.policy, "calls": 10}
    assert not _reserved(edition, job, history, "")


def test_public_basis_uses_only_the_cited_rows_and_surviving_quote() -> None:
    packet = self_packet(uuid4(), facts(), ("Moon.house",))
    n = next(i for i, (k, _) in enumerate(packet.rows, 1) if k == "Moon.sign")
    note = {"quote": "Ваш отклик", "facts": [n, n], "link": "Это одно из возможных прочтений."}
    body = "Ваш отклик бывает разным."
    pair = {"sections": {"core": body, "impression": "Другой раздел"}, "notes": {"core": note}}

    def basis(value: object, final: str = body) -> dict[str, str]:
        raw = json.dumps({**pair, "notes": {"core": value}}, ensure_ascii=False)
        return five.public_basis(packet, {"part1": raw}, {"core": final})

    assert basis(note) == {
        "core": (
            "«Ваш отклик»\nЛуна · Знак: Лев\n"
            "Луна · Дом: недостаточно данных для точного расчёта\nЭто одно из возможных прочтений."
        )
    }
    assert not basis(note, "Новый текст") and not basis(note, body + body)
    for wrong in (
        None,
        {},
        {**note, "link": "Moon.sign"},
        {**note, "link": "(f1)"},
        {**note, "quote": ""},
        {**note, "facts": [n, 0]},
        {**note, "facts": [True]},
        {**note, "facts": [999]},
        {**note, "facts": [-1]},
    ):
        assert not basis(wrong)


def test_frozen_five_messages() -> None:
    import hashlib

    packet = self_packet(uuid4(), facts(False), ("Moon.house",))
    a = five.accept(packet, {"portrait": "Private study", "chapter_plan": dict.fromkeys(five.PARTS, "Idea")})
    wires = [
        SelfRequest(packet, "research", "self_chapter_v3_five"),
        SelfRequest(packet, None, "self_chapter_v3_five", research="Private study"),
        *[SelfRequest(a, k, "self_chapter_v3_five") for k in five.PARTS],
    ]
    from app.modules.astrotype_v2.self_editor import Manuscript, editor_messages

    calls = [w.messages() for w in wires] + [
        editor_messages(Manuscript.freeze(uuid4(), a, {k: "Body " + k for k in a.plan.keys}))
    ]
    assert (
        hashlib.sha256(json.dumps(calls, ensure_ascii=False).encode()).hexdigest()
        == "4dcfd3e6acbeeaf17d62988f1d1ed8b10ade22fb1f3798f83b64c643879a8341"
    )


def test_person_projection() -> None:
    import pytest

    from app.modules.astrotype_v2.self_editor import Manuscript, editor_messages

    packet = self_packet(uuid4(), facts(False) | {"name": "PrivateName"}, ("Moon.house",))
    from typing import Literal

    prompt: Literal["self_chapter_v3_person"] = "self_chapter_v3_person"
    study = SelfRequest(packet, "research", prompt).messages()
    assert study == SelfRequest(packet, "research", "self_chapter_v3_five").messages()
    data = json.loads(study[1]["content"])
    synthesis = SelfRequest(packet, "person", prompt, research="Raw study").messages()
    assert json.loads(synthesis[1]["content"]) == {**data, "research": "Raw study"}
    planner = SelfRequest(packet, None, prompt, research="Human portrait").messages()
    assert json.loads(planner[1]["content"]) == {
        "portrait": "Human portrait",
        "book": data["book"],
        "limits": data["limits"],
    }
    plan = dict.fromkeys(five.PARTS, "Idea")
    accepted = five.accept(packet, {"portrait": "Human portrait", "chapter_plan": plan}, person=True)
    editor = editor_messages(Manuscript.freeze(uuid4(), accepted, {k: "Body " + k for k in accepted.plan.keys}))
    import hashlib

    authors = [SelfRequest(accepted, k, prompt).messages() for k in five.PARTS]
    calls = [study, synthesis, planner, *authors, editor]
    assert (
        hashlib.sha256(json.dumps(calls, ensure_ascii=False).encode()).hexdigest()
        == "b110c5d710d64b4f53076eb807499fff62bc7ff9f1f52857e6d792cbf83cb594"
    )
    for wire in [editor, *authors]:
        body = json.loads(wire[1]["content"])
        assert body["portrait"] == "Human portrait" and body["chapter_plan"] == plan
        assert body["reference"] == {"facts": data["facts"], "units": data["units"]}
        assert "facts" not in body and body["limits"] == data["limits"]
        assert not any(x in str(wire) for x in ("Raw study", "PrivateName", packet.scope))
    with pytest.raises(ValueError):
        SelfRequest(accepted, "part1", "self_chapter_v3_five").messages()
    with pytest.raises(ValueError):
        SelfRequest(packet, "person", prompt).messages()


def test_nested_notes_are_not_an_extra_chapter() -> None:
    import pytest

    sections = {"core": "Точно. ", "impression": "Другой текст."}
    note = {"core": {"facts": ["Moon.sign"], "quote": "Точно.", "link": "Пояснение."}}
    raw = {"sections": {**sections, "notes": note}, "notes": note}
    with pytest.raises(ValueError):
        five.AnnotatedPair.model_validate(raw)
    pair = five.NamedPair.model_validate(raw)
    assert pair.sections == sections and pair.notes == note
    assert five.NamedPair.model_validate({**raw, "notes": {}}).notes is None
    assert five.NamedPair.model_validate({"sections": raw["sections"]}).notes == note
    with pytest.raises(ValueError):
        five.NamedPair.model_validate({"sections": {"core": "А", "notes": note}}).checked(
            "part1", self_packet(uuid4(), facts(), ())
        )


def test_named_basis_never_counts_positions() -> None:
    from dataclasses import replace

    packet = self_packet(uuid4(), facts(), ())

    def basis(refs: list[object], link: str) -> dict[str, str]:
        raw = json.dumps(
            {
                "sections": {"core": "Мысль.", "impression": "Текст."},
                "notes": {"core": {"quote": "Мысль.", "facts": refs, "link": link}},
            }
        )
        return five.public_basis(
            replace(packet, rows=packet.rows[::-1]), {"part1": raw}, {"core": "Мысль."}, named=True
        )

    assert "Солнце · Знак: Лев" in basis(["Sun.sign"], "Положение Солнца во Льве.")["core"]
    assert not basis([1], "Положение Солнца.")
    assert not basis(["Moon.sign"], "Положение Солнца в Раке в десятом доме.")
    assert not basis(["Sun.sign", "Sun.house"], "Положение Солнца.")
    assert not basis(["Mars.sign"], "Марс (факт 10) и Венера.")
    assert not basis(["Mars.sign"], "Марс (факт 10).")
    assert basis(["Mars.sign"], "Марс в Рыбах.")
    assert not basis(["Mars.sign", "Moon.sign"], "Марса и Луны, а также их квадрат.")
    assert basis(["Mars:Moon.aspect"], "Марса и Луны, а также их квадрат.")
    assert not basis(["Mars:Moon.aspect"], "Марса и Луны, а также их тригон.")
    assert not basis(["Sun.sign"], "Положение Солнца в Раке может читаться иначе.")
    assert not basis(["Moon.sign"], "Луна в 5-м доме может читаться иначе.")
    assert not basis(["Mercury.retrograde"], "Меркурий в Рыбах связан с этим.")


def test_named_requests_round_trip() -> None:
    import pytest

    from app.modules.astrotype_v2.llm_segments import accept_self
    from app.modules.astrotype_v2.self_editor import Manuscript, editor_messages

    packet = self_packet(uuid4(), facts(), ("Moon.house",))
    a = accept_self(
        packet,
        {"portrait": "Personal", "chapter_plan": dict.fromkeys(five.PARTS, "Idea")},
        prompt="self_chapter_v3_named",
    )
    assert a.person and a.named
    planner = SelfRequest(packet, None, "self_chapter_v3_named", research="Personal").messages()
    assert "без заголовков" in planner[0]["content"] and "финал" in planner[0]["content"]
    assert set(json.loads(planner[1]["content"])) == {"book", "portrait", "limits"}
    for part in five.PARTS:
        wire = SelfRequest(a, part, "self_chapter_v3_named").messages()
        assert "без справки" in wire[0]["content"]
        assert ("замысел первой главы" in wire[0]["content"]) == (part == "part5")
        rows = json.loads(wire[1]["content"])["reference"]["facts"]
        assert rows == [{"ref": k, **json.loads(raw)} for k, raw in packet.rows]
        assert "reference.facts" in wire[0]["content"] and "ref" in wire[0]["content"]
    with pytest.raises(ValueError):
        SelfRequest(a, "part1", "self_chapter_v3_person").messages()
    editor = editor_messages(Manuscript.freeze(uuid4(), a, {k: "Body " + k for k in a.plan.keys}))
    assert json.loads(editor[1]["content"])["reference"]["facts"] == rows
    assert "начало и финал" in editor[0]["content"] and "исходной рукописи" in editor[0]["content"]
