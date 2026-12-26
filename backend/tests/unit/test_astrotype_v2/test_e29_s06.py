from __future__ import annotations

import json
from uuid import uuid4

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
