from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import segment_inputs as si


def facts(retro: bool = False) -> dict[str, object]:
    return {
        "Moon.sign": "Leo",
        "Mars.sign": "Pisces",
        "Mercury.retrograde": retro,
        "Venus.sign": "Aries",
        "Sun.sign": "Leo",
        "Mars:Moon.aspect": "square",
        "Moon:Mars.orb_degrees": 1.5,
    }


def test_e29_06_01_projection() -> None:
    data = facts() | {
        "profile": {"id": "private-id", "location": [45.12345, {"clock": "private-time"}]},
        "Sun.house": {"name": "private-name"},
        "Mercury.sign": "private-sign",
        "unknown.share": 0.12345,
    }
    packet = si.self_packet(uuid4(), data, ("Moon.house", "private-limit"))
    wire = json.dumps(packet.payload())
    assert "private" not in wire and "12345" not in wire and "Moon.house" not in wire
    assert "Leo" in wire and "square" in wire and "1.5" in wire and "house" in wire
    assert set(packet.refs.values()) == {
        "Moon.sign",
        "Mars.sign",
        "Mercury.retrograde",
        "Venus.sign",
        "Sun.sign",
        "Mars:Moon.aspect",
    }
    assert packet.refs.keys().isdisjoint(si.self_packet(uuid4(), data, ()).refs)


def test_e29_06_01_composition() -> None:
    from app.chart_engine.ephemeris import PLANET_NAMES
    from app.chart_engine.features import SIGN_ELEMENTS

    group = "element:" + SIGN_ELEMENTS["Leo"]
    people = sorted(PLANET_NAMES)
    source = facts() | {group + ".share": round(1 / len(people), 3)}
    proof: dict[str, object] = {
        "proofs": {
            group + ".members": {"status": "stable", "value": ["Moon"], "note": "private"},
            "element.population": {"status": "stable", "value": people},
        }
    }
    packet = si.self_packet(uuid4(), source, (), proof_snapshot=proof)
    assert group + ".share" in packet.refs.values() and "private" not in json.dumps(packet.payload())
    assert group + ".share" not in si.self_packet(uuid4(), source, ()).refs.values()


def synthesis(packet: si.SelfPacket, limit: str = "local caveat") -> dict[str, Any]:
    refs = {key: ref for ref, key in packet.refs.items()}
    roles = ["pattern", "contact", "cue", "feeling", "value", "step", "trust", "tension", "side_effect", "application"]
    hypotheses = [
        {
            "role": role,
            "idea": "hypothesis " + role,
            "supports": [refs["Venus.sign"]],
            "counterpoints": [],
            "limits": "conditional",
        }
        for role in roles
    ]
    hypotheses[0]["supports"] = [refs["Moon.sign"], refs["Mars.sign"]]
    hypotheses[2].update(supports=[refs["Mercury.retrograde"]], counterpoints=[refs["Sun.sign"]], limits=limit)
    return {"version": "self_synthesis_v3", "hypotheses": hypotheses, "conflicts": []}


def test_e29_06_02_references() -> None:
    p = si.self_packet(uuid4(), facts(), ())
    other = si.self_packet(uuid4(), facts(), ())
    valid = synthesis(p)
    assert ll.accept_self(p, valid).plan.complete
    for bad in (None, {}, valid | {"conflicts": None}, valid | {"version": "old"}, synthesis(other)):
        with pytest.raises(ValueError):
            ll.accept_self(p, bad)
    valid["hypotheses"][2]["counterpoints"] = [next(iter(other.refs))]
    with pytest.raises(ValueError):
        ll.accept_self(p, valid)


def test_e29_06_04_scope() -> None:
    def make(retro: bool, key: str) -> dict[str, object]:
        packet = si.self_packet(uuid4(), facts(retro), ())
        return si.self_chapter(ll.accept_self(packet, synthesis(packet, "new limit" if retro else "old limit")), key)

    before, after = make(False, "perception"), make(True, "perception")
    assert "old limit" in json.dumps(before) and "new limit" in json.dumps(after)
    assert "retrograde" in json.dumps(after) and "Sun" in json.dumps(after)
    assert "Venus" not in json.dumps(after)
    other = make(True, "closeness")
    assert other == make(False, "closeness") and "new limit" not in json.dumps(other)
    assert "Mercury" not in json.dumps(other) and "hypothesis cue" not in json.dumps(other)
    with pytest.raises(ValueError):
        make(True, "wrong")
