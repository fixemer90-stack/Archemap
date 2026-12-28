"""E30: historical characterization and versioned portrait context."""

import json
from typing import Any
from uuid import uuid4

import pytest
from tests.unit.test_astrotype_v2.test_e29_s06 import capture_wire, facts, synthesis

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2.outline import SELF_V3
from app.modules.astrotype_v2.segment_inputs import SelfPacket, self_packet


async def test_e30_historical_projection() -> None:
    # The historical prompt hid unselected facts. This is not a goal for new jobs.
    inputs = []
    for flag in (False, True):
        packet = self_packet(uuid4(), facts(flag), (), scope="1234567890abcdef")
        accepted = ll.accept_self(packet, synthesis(packet))
        wire = {key: await capture_wire(accepted, key) for key in (None, *accepted.plan.keys)}
        assert len(json.loads(wire[None][1]["content"])["facts"]) == len(packet.rows) == 6
        for key in ("desires", "action"):
            assert len(json.loads(wire[key][1]["content"])["facts"]) == 1
        inputs.append(wire)
    assert {key for key in inputs[0] if inputs[0][key] != inputs[1][key]} == {None, "perception"}


def portrait(packet: SelfPacket) -> dict[str, Any]:
    refs = {value: key for key, value in packet.refs.items()}
    return {
        "version": "self_portrait_v1",
        "portrait": "Taking a pause could protect a choice, or simply leave room to think.",
        "threads": [
            {
                "id": "choice",
                "idea": "Keeping a say in how to proceed.",
                "supports": [refs["Moon.sign"], refs["Mars.sign"]],
                "counterpoints": [refs["Sun.sign"]],
                "limits": "Time to reflect may also matter.",
            }
        ],
        "chapter_plan": [{"key": t.key, "idea": f"Angle for {t.key}", "threads": ["choice"]} for t in SELF_V3],
    }


def test_e30_portrait_contract() -> None:
    packet = self_packet(uuid4(), facts(), ())
    raw = portrait(packet)
    accepted = ll.accept_self(packet, raw, prompt="self_chapter_v3_portrait")
    assert json.loads(accepted.synthesis_json) == raw
    assert accepted.plan.keys == tuple(t.key for t in SELF_V3)
    assert accepted.plan.chapters[4].ideas[0].conclusion == "Angle for desires"
    assert accepted.plan.chapters[5].ideas[0].conclusion == "Angle for action"
    with pytest.raises(ValueError):
        ll.accept_self(packet, raw)
    with pytest.raises(ValueError):
        ll.accept_self(packet, synthesis(packet), prompt="self_chapter_v3_portrait")


@pytest.mark.parametrize("defect", ["foreign", "counter", "shared", "unknown", "duplicate", "order", "scope"])
def test_e30_reject_mixed_material(defect: str) -> None:
    packet = self_packet(uuid4(), facts(), ())
    raw = portrait(packet)
    thread = raw["threads"][0]
    if defect == "foreign":
        thread["supports"].append("foreign")
    elif defect == "counter":
        thread["counterpoints"].append(thread["supports"][0])
    elif defect == "shared":
        thread["supports"].pop()
        raw["threads"].append({**thread, "id": "other"})
        raw["chapter_plan"][0]["threads"].append("other")
    elif defect == "unknown":
        raw["chapter_plan"][0]["threads"].append("other")
    elif defect == "duplicate":
        raw["threads"].append(thread)
    elif defect == "order":
        raw["chapter_plan"].reverse()
    else:
        raw["portrait"] = packet.scope
    with pytest.raises(ValueError):
        ll.accept_self(packet, raw, prompt="self_chapter_v3_portrait")
