from __future__ import annotations

import json
from typing import Any
from uuid import uuid4

import pytest
import respx

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import segment_inputs as si
from app.modules.llm.providers.deepseek import DeepSeekProvider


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


@pytest.mark.parametrize("field", ["idea", "limits"])
@pytest.mark.parametrize("marker", ["foreign", "nul"])
def test_e29_06_02_invalid_prose(field: str, marker: str) -> None:
    packet = si.self_packet(uuid4(), facts(), ())
    other = si.self_packet(uuid4(), facts(), ())
    raw = synthesis(packet)
    token = next(iter(other.refs)) if marker == "foreign" else "\x00"
    raw["hypotheses"][2][field] = f"before({token})after"
    with pytest.raises(ValueError):
        ll.accept_self(packet, raw)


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


async def capture_wire(accepted: ll.AcceptedSelf, key: str | None) -> list[dict[str, str]]:
    request = ll.self_request(accepted.packet if key is None else accepted, key)
    expected = request.messages()
    provider = DeepSeekProvider(api_key=uuid4().hex, model="mock", timeout_seconds=2, max_retries=0)
    body = (
        {"version": "self_chapter_v3", "key": key, "body": "An alternative interpretation."}
        if key
        else json.loads(accepted.synthesis_json)
    )
    response = {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(body)}}]}
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post("https://api.deepseek.com/chat/completions").respond(200, json=response)
        failures: list[ll.CapacityFailure] = []
        result = await ll.send_self(provider, request, limit_bytes=request.input_bytes, record=failures.append)
        assert not failures
        assert route.call_count == 1
        messages: list[dict[str, str]] = json.loads(route.calls[0].request.content)["messages"]
    assert messages == expected and [x["role"] for x in messages] == ["system", "user"]
    payload = si.self_chapter(accepted, key) if key else accepted.packet.payload()
    if key:
        assert payload.pop("version") == "self_author_input_v3"
    assert json.loads(messages[1]["content"]) == payload
    assert "local caveat" not in messages[0]["content"]
    assert str(accepted.packet.snapshot_id) not in json.dumps(messages)
    if key:
        assert isinstance(result, ll.SelfChapter) and result.body == body["body"]
    else:
        assert result == accepted
    return messages


async def test_e29_06_05_wire() -> None:
    packet = si.self_packet(uuid4(), facts(), ())
    accepted = ll.accept_self(packet, synthesis(packet))
    for key in (None, "perception", "closeness"):
        await capture_wire(accepted, key)


async def test_e29_06_06_capacity() -> None:
    packet = si.self_packet(uuid4(), facts(), ())
    accepted = ll.accept_self(packet, synthesis(packet, "counter-at-tail"))
    request = ll.self_request(accepted, "perception")
    before = request.messages()
    assert "counter-at-tail" in str(before) and "Sun" in str(before)
    provider = DeepSeekProvider(api_key=uuid4().hex, model="mock", timeout_seconds=2, max_retries=0)
    failures: list[ll.CapacityFailure] = []
    with respx.mock(assert_all_mocked=True) as mock:
        with pytest.raises(ValueError, match="self_context_exceeded"):
            await ll.send_self(provider, request, limit_bytes=request.input_bytes - 1, record=failures.append)
        assert mock.calls.call_count == 0
    assert failures == [ll.CapacityFailure(request.input_bytes, request.input_bytes - 1)]
    assert failures[0].decision == "rebuild_input" and before == request.messages()
