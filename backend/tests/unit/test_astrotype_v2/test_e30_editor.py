# ruff: noqa: RUF001
import json
from uuid import uuid4

import pytest
import respx
from tests.unit.test_astrotype_v2.test_e29_s06 import facts
from tests.unit.test_astrotype_v2.test_e30_s01 import portrait

from app.modules.astrotype_v2 import self_editor as ed
from app.modules.astrotype_v2.llm_segments import accept_self
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.llm.providers.deepseek import DeepSeekProvider


def manuscript() -> ed.Manuscript:
    packet = self_packet(uuid4(), facts(), ("Moon.house",))
    accepted = accept_self(packet, portrait(packet), prompt="self_chapter_v3_portrait")
    bodies = {key: f"Возможно, вам хочется тишины. Вариант {i}." for i, key in enumerate(accepted.plan.keys)}
    bodies["action"] = "Сначала выбор. Затем шаг.  \n\nЕщё шаг. ААА"
    return ed.Manuscript.freeze(uuid4(), accepted, bodies)


def change(before: str, after: str, key: str = "action") -> ed.Change:
    return ed.Change(key=key, before=before, after=after)


def test_original_offsets() -> None:
    source = manuscript()
    patch = ed.Edit(
        version="self_edit_v1",
        changes=[change("выбор", "Затем"), change("Затем", "Потом"), change("тишины", " времени ", "desires")],
    )
    result = source.apply(patch, source.digest)
    assert result["action"] == "Сначала Затем. Потом шаг.  \n\nЕщё шаг. ААА"
    assert "  времени ." in result["desires"]
    assert result["potential"] == dict(source.bodies)["potential"]
    assert source.apply(ed.Edit(version="self_edit_v1", changes=[]), source.digest) == dict(source.bodies)
    with pytest.raises(ValueError):
        source.apply(patch, manuscript().digest)


@pytest.mark.parametrize(
    "bad",
    [
        change("шаг", "ш"),
        change("АА", "а"),
        change("выбор.", "другое"),
        change("шаг", "ш", "extra"),
        change("нет", "слово"),
        change("Затем", "Луна (f1)"),
        change("Затем", "\x00"),
        change("Затем", "Солнце в Овне."),
    ],
)
def test_atomic_failure(bad: ed.Change) -> None:
    source = manuscript()
    before = dict(source.bodies)
    with pytest.raises(ValueError):
        source.apply(ed.Edit(version="self_edit_v1", changes=[change("выбор", "путь"), bad]), source.digest)
    assert dict(source.bodies) == before


@pytest.mark.parametrize("finish", ["stop", "length"])
async def test_whole_request(finish: str) -> None:
    source = manuscript()
    provider = DeepSeekProvider(api_key=uuid4().hex, model="mock", timeout_seconds=2, max_retries=0)
    patch = ed.Edit(version="self_edit_v1", changes=[change("выбор", "путь")])
    reply = {"choices": [{"finish_reason": finish, "message": {"content": patch.model_dump_json()}}]}
    bodies = dict(reversed(source.bodies))
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post("https://api.deepseek.com/chat/completions").respond(200, json=reply)
        with pytest.raises(ValueError, match="self_chapter_set"):
            ed.Manuscript.freeze(
                source.edition_id, source.accepted, {k: v for k, v in bodies.items() if k != "potential"}
            )
        reordered = ed.Manuscript.freeze(source.edition_id, source.accepted, bodies)
        assert source.digest == reordered.digest
        with pytest.raises(ValueError, match="self_context_exceeded"):
            await ed.review(provider, reordered, limit_bytes=1)
        assert not route.called
        if finish == "stop":
            decision = await ed.review(provider, reordered, limit_bytes=100000)
            assert decision.patch == patch and decision.digest == source.digest
            assert dict(decision.bodies) == source.apply(patch, source.digest)
        else:
            with pytest.raises(ValueError, match="incomplete"):
                await ed.review(provider, reordered, limit_bytes=100000)
        assert route.call_count == 1
        messages = json.loads(route.calls[0].request.content)["messages"]
        data = json.loads(messages[1]["content"])
        assert [(c["key"], c["body"]) for c in data["chapters"]] == list(source.bodies)
        assert all(
            str(secret) not in str(messages)
            for secret in (
                source.digest,
                source.edition_id,
                source.accepted.packet.snapshot_id,
                source.accepted.packet.scope,
            )
        )
        assert data["chapter_plan"] == json.loads(source.accepted.synthesis_json)["chapter_plan"]
        assert data["limits"] == source.accepted.packet.payload()["limits"]
        assert data["facts"] == [
            dict(json.loads(row), ref=f"f{i}") for i, (_, row) in enumerate(source.accepted.packet.rows, 1)
        ]
        assert "priority" not in data and "self_edit_v1" in messages[0]["content"]
