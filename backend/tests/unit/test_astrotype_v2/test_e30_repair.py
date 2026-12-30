# ruff: noqa: RUF001
import json

import pytest

from app.modules.astrotype_v2 import self_repair as r
from app.modules.astrotype_v2.self_markdown import parse_local

SOURCE = "# Выбор\n\nВажноо подумать.\n\nДайте — время.\n\nСилы естьь."
DOC = parse_local(SOURCE)


def change(i: int, a: str, b: str) -> dict[str, object]:
    return dict(block_id=i, original=a, replacement=b, reason="typo")


def packet(*items: object) -> str:
    return json.dumps(dict(version="proof_v2", title_hint=None, corrections=items))


A = change(2, "Важноо", "Важно")
B = change(4, "естьь", "есть")
BAD = change(3, "Дайте — время", "Подарите время")
MIX = packet(A, B, BAD, change(1, "Выбор", "Выбор"))


def test_scope_and_lock() -> None:
    state = r.replay(DOC, (MIX,))
    assert state.body == SOURCE.replace("Важноо", "Важно").replace("естьь", "есть")
    data = json.loads(r.messages(DOC, state)[1]["content"])
    assert [x["id"] for x in data["blocks"]] == [3] and data["issues"][0]["reason"] == "unsafe_proof_span"
    end = r.replay(DOC, (MIX, packet(change(2, "Важноо", "Иначе"), change(3, "Дайте", "Уделите"))))
    assert not end.pending and end.body == state.body.replace("Дайте", "Уделите")
    assert DOC.source_markdown == SOURCE


def test_budget_and_stall() -> None:
    assert r.replay(DOC, ("{}",)).pending
    assert not r.replay(DOC, ("{}", "{}")).pending
    assert not r.replay(DOC, (MIX, MIX)).pending
    assert r.replay(DOC, ("{}", MIX)).pending
    assert not r.replay(DOC, ("{}", MIX, packet(BAD))).pending
    with pytest.raises(ValueError):
        r.replay(DOC, (packet(A), MIX))


def test_invalid_item_and_overlap() -> None:
    state = r.replay(DOC, (packet(A, change(2, "Важноо", "Иначе"), dict(block_id=3), B),))
    assert "Важно подумать" in state.body and "Силы есть." in state.body and state.pending
    assert not r.replay(DOC, (packet(change(1, "Выбор", "Выбор")),)).pending
