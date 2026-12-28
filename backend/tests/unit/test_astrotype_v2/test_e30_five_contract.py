import json
from uuid import uuid4

import pytest
from tests.unit.test_astrotype_v2.test_e29_s06 import facts

from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.llm_segments import SelfRequest
from app.modules.astrotype_v2.segment_inputs import self_packet


@pytest.mark.parametrize("retro", [False, True])
def test_five_projection(retro: bool) -> None:
    packet = self_packet(uuid4(), facts(retro) | {"name": "private-name"}, ("Moon.house",))
    plan = {p: "  " + p + "  " for p in five.PARTS}
    accepted = five.accept(packet, {"portrait": "Study", "chapter_plan": plan})
    for key in five.PARTS:
        wire = SelfRequest(accepted, key, "self_chapter_v3_five").messages()
        assert "private-name" not in str(wire) and packet.scope not in str(wire)
        data = json.loads(wire[1]["content"])
        assert data["key"] == key and data["chapter_plan"] == plan and data["portrait"] == "Study"
        assert data["limits"] == packet.payload()["limits"] and data["limits"]
        assert data["facts"] == [json.loads(row) for _, row in packet.rows]
        assert tuple(data["book"][key]["sections"]) == five.keys(key)
    assert five.Plan.model_validate(plan).chapter_plan == plan
    with pytest.raises(ValueError):
        five.Plan.model_validate({**plan, "extra": "unexpected"})
    with pytest.raises(ValueError):
        five.accept(packet, {"portrait": "Study", "chapter_plan": {**plan, "part4": "  "}})


def test_five_pair_preserves_text() -> None:
    packet = self_packet(uuid4(), facts(False), ())
    sections = {"core": "Да.", "impression": "  Первая строка.\n\n" + "Вот пример. " * 3000}
    choice = {"message": {"content": json.dumps({"sections": sections})}}
    pair = five.decode({"choices": [{**choice, "finish_reason": "stop"}]}, five.Pair)
    assert pair.checked("part1", packet) == sections
    assert five.expand(five.PROMPT, {"part1": pair.model_dump_json()}) == sections
    with pytest.raises(ValueError, match="wrong_pair"):
        pair.checked("part2", packet)
    with pytest.raises(ValueError, match="incomplete"):
        five.decode({"choices": [{**choice, "finish_reason": "length"}]}, five.Pair)
