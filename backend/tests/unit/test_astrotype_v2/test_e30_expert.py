# ruff: noqa: RUF001
import json
from uuid import uuid4

import pytest

from app.modules.astrotype_v2 import self_expert as expert
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from app.modules.astrotype_v2.self_markdown import parse_local

SOURCE = "# Выбор\r\n\r\n##Тема\r\n\r\nВажноо понять.  "
PACKET = SelfPacket(uuid4(), "0123456789abcdef", (), ())
FIX = dict(block_id=3, original="Важноо", replacement="Важно", reason="typo")


def answer(text: str, finish: str = "stop") -> dict[str, object]:
    return {"choices": [{"finish_reason": finish, "message": {"content": text}}]}


def test_original() -> None:
    assert expert.decode(answer(SOURCE), PACKET).body == SOURCE
    for bad in ("", "Марс (f1)", "\x00", PACKET.scope):
        with pytest.raises(ValueError):
            expert.decode(answer(bad), PACKET)
    with pytest.raises(ValueError):
        expert.decode(answer(SOURCE, "length"), PACKET)


@pytest.mark.parametrize("changes", [[FIX], [FIX, FIX], [], None])
def test_atomic(changes: list[dict[str, object]] | None) -> None:
    raw = json.dumps(dict(version="proof_v2", corrections=changes, title_hint=None))
    result = expert.decode(answer(raw), PACKET, SOURCE, parse_local(SOURCE).digest)
    assert result.body == (SOURCE.replace("Важноо", "Важно") if changes == [FIX] else SOURCE)
    assert result.rejected == (changes is None or changes == [FIX, FIX])


@pytest.mark.parametrize(
    ("source", "digest", "finish"),
    [
        (SOURCE, "stale", "stop"),
        (SOURCE, parse_local(SOURCE).digest, "length"),
        ("Марс (f1)", parse_local("Марс (f1)").digest, "stop"),
    ],
)
def test_no_reserve(source: str, digest: str, finish: str) -> None:
    with pytest.raises(ValueError):
        expert.decode(answer("{}", finish), PACKET, source, digest)
