"""E30: historical characterization and versioned portrait context."""

import json
from uuid import uuid4

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2.segment_inputs import self_packet
from tests.unit.test_astrotype_v2.test_e29_s06 import capture_wire, facts, synthesis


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
