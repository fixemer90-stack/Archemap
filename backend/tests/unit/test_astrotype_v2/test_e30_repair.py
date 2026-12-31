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


def test_same_block_locked_and_narrower_round() -> None:
    first = packet(A, change(2, "ошибка", "исправление"), BAD)
    second = packet(change(2, "Важноо", "Иначе"), change(3, "Дайте", "Уделите"))
    state = r.replay(DOC, (first, second))
    assert state.pending and state.scope == {2}
    data = json.loads(r.messages(DOC, state)[1]["content"])
    assert data["locked"] == [A] and [b["id"] for b in data["blocks"]] == [2]
    last = r.replay(DOC, (first, second, packet(change(2, "Важноо", "Иначе"))))
    assert not last.pending and last.body == SOURCE.replace("Важноо", "Важно").replace("Дайте", "Уделите")


def test_guard_preserves_prior_and_independent_changes() -> None:
    def guard(body: str) -> None:
        if "Ошибка" in body:
            raise ValueError("private")

    state = r.replay(DOC, (packet(A, change(3, "Дайте", "Ошибка"), B),), guard)
    assert state.accepted and len(state.accepted) == 2 and state.scope == {3}
    assert "private" not in str(state.issues)
    assert not r.replay(DOC, (MIX, "not json")).pending
