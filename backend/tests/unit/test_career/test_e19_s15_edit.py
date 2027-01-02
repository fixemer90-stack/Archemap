# ruff: noqa: RUF001
import json

import pytest

from app.modules.astrotype_v2.self_markdown import parse_local
from app.modules.career.expert_author import Incomplete, Manuscript
from app.modules.career.expert_document import ProofAnswer, prepare

TEXT = "# Выбор\n\n## Практика\n\nВыы аналитки, а не дизайнер.\n\n## Практика\n\nВамм полезно учиться."
SOURCE = Manuscript(body=TEXT)
DIGEST = parse_local(TEXT).digest


def change(i: int, old: str, new: str, reason: str = "typo") -> dict[str, object]:
    return dict(block_id=i, original=old, replacement=new, reason=reason)


def packet(*items: object) -> ProofAnswer:
    return ProofAnswer(
        digest=DIGEST, finish="stop", raw=json.dumps(dict(version="proof_v2", title_hint=None, corrections=items))
    )


GOOD = change(3, "аналитки", "аналитик")
BAD = change(3, "дизайнер", "юрист")
BAD2 = change(5, "полезно", "вредно")
MIX = packet(GOOD, BAD, BAD2)


def test_original_locks_scope_and_two_retries() -> None:
    first = prepare(SOURCE, (), calls=4)
    assert first.document is None and first.stage == "proof"
    assert len(json.loads(first.messages[1]["content"])["blocks"]) == 5
    second = prepare(SOURCE, (MIX,), calls=4)
    data = json.loads(second.messages[1]["content"])
    assert second.document is None and second.stage == "proof_retry1"
    assert [b["id"] for b in data["blocks"]] == [3, 5] and data["locked"] == [GOOD]
    retry = packet(change(3, "аналитки", "аналитика"), change(3, "Выы", "Вы"), BAD2)
    third = prepare(SOURCE, (MIX, retry), calls=4)
    assert third.document is None and third.stage == "proof_retry2"
    assert [b["id"] for b in json.loads(third.messages[1]["content"])["blocks"]] == [3, 5]
    final = prepare(SOURCE, (MIX, retry, packet(change(5, "Вамм", "Вам"))), calls=4)
    assert final.document is not None and not final.messages and final.stage is None
    assert final.document.source_markdown == TEXT.replace("аналитки", "аналитик").replace("Вамм", "Вам").replace(
        "Выы", "Вы"
    )
    assert [c.heading_id for c in final.document.outline.chapters] == [2, 4]
    assert SOURCE.body == TEXT


def test_shrink_stall_and_cap() -> None:
    step = prepare(SOURCE, (MIX, packet(BAD2)), calls=4)
    assert [b["id"] for b in json.loads(step.messages[1]["content"])["blocks"]] == [5]
    for cap, seq in [(2, (MIX,)), (3, (MIX, packet(BAD2))), (4, (MIX, MIX))]:
        final = prepare(SOURCE, seq, calls=cap)
        assert final.document is not None and final.document.source_markdown == TEXT.replace("аналитки", "аналитик")
        assert not final.messages and final.rejected


def test_unreadable_packet_and_no_widening() -> None:
    broken = ProofAnswer(digest=DIGEST, finish="stop", raw="{")
    assert len(json.loads(prepare(SOURCE, (broken,), calls=4).messages[1]["content"])["blocks"]) == 5
    assert not prepare(SOURCE, (packet(BAD), broken), calls=4).messages
    for seq in [(broken, broken), (packet(change(3, "не дизайнер", "дизайнер"), BAD, BAD2),)]:
        result = prepare(SOURCE, seq, calls=1 + len(seq))
        assert result.document is not None and result.document.source_markdown == TEXT and result.rejected


@pytest.mark.parametrize("finish", ["length", None, "content_filter"])
def test_unknown_or_interrupted(finish: str | None) -> None:
    with pytest.raises(ValueError):
        prepare(SOURCE, (ProofAnswer(digest=DIGEST, finish=finish, raw=packet().raw),), calls=4)


def test_stale_extra_and_incomplete() -> None:
    with pytest.raises(ValueError):
        prepare(Manuscript(body=TEXT + "!"), (MIX,), calls=4)
    with pytest.raises(ValueError):
        prepare(Incomplete(), (), calls=4)
    with pytest.raises(ValueError):
        prepare(SOURCE, (packet(), MIX), calls=4)
    with pytest.raises(ValueError):
        prepare(SOURCE, (MIX, MIX), calls=2)
    for cap in (True, 1, 5):
        with pytest.raises(ValueError):
            prepare(SOURCE, (), calls=cap)


def test_original_and_localized_heading_survive_replay() -> None:
    source = Manuscript(body="# Выбор\n\n## Меркурий в Virgo\n\nНе меняйте курс за 3 дня.")
    start = prepare(source, (), calls=2)
    answer = ProofAnswer(
        start.digest,
        "stop",
        packet(
            change(2, "Virgo", "Деве", "accidental_language"), change(3, "Не меняйте", "Меняйте"), change(3, "3", "5")
        ).raw,
    )
    end = prepare(source, (answer,), calls=2)
    assert end.rejected and end.document is not None
    assert end.document.source_markdown == source.body.replace("Virgo", "Деве")
    assert end.document.outline == parse_local(source.body).outline
    assert prepare(source, (answer,), calls=2) == end


def test_no_changes_is_not_a_rejection() -> None:
    step = prepare(SOURCE, (packet(),), calls=4)
    assert not step.rejected and step.document is not None and not step.messages
    assert step.document.source_markdown == TEXT
