# ruff: noqa: RUF001  # Russian prose with literal Latin reference labels.
import json
from dataclasses import replace
from uuid import uuid4

import pytest
import respx
from tests.unit.test_astrotype_v2.test_e29_s06 import facts, synthesis
from tests.unit.test_astrotype_v2.test_e29_s07 import chapter

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2.outline import SELF_V3
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.astrotype_v2.segment_validation import SelfRefusalError, check_self_prose
from app.modules.llm.providers.deepseek import DeepSeekProvider


def test_e29_12_08_version() -> None:
    packet = self_packet(uuid4(), facts(), ())
    accepted = ll.accept_self(packet, synthesis(packet))
    request = ll.SelfRequest(accepted, "core", "self_chapter_v3_explicit")
    system, user = request.messages()
    payload = json.loads(user["content"])
    assert payload["version"] == "self_author_input_v3" and payload["key"] == "core"
    assert '"version": "self_chapter_v3"' in system["content"]
    assert "только key" in system["content"]
    assert "version, key из задания" not in system["content"]
    archived, original = ll.SelfRequest(accepted, "core", "self_chapter_v3_free").messages()
    assert "version, key из задания" in archived["content"]
    assert original == user
    assert archived["content"].split("Ответь на вопрос")[1] == system["content"].split("Ответь на вопрос")[1]


@pytest.mark.parametrize("key", [topic.key for topic in SELF_V3])
@pytest.mark.parametrize("repair", [False, True])
@pytest.mark.parametrize("legacy", [False, True])
async def test_e29_12_09_offline(key: str, repair: bool, legacy: bool) -> None:
    packet = self_packet(uuid4(), facts(), ())
    request = ll.self_request(ll.accept_self(packet, synthesis(packet)), key)
    if legacy:
        request = replace(request, chapter_prompt="self_chapter_v3_wording")
    if repair:
        request = replace(request, repair=ll.ChapterRepair("internal_reference", draft="draft"))
    body = "  Вы можете взять паузу.\n\nИ продолжить позже.  "
    provider = DeepSeekProvider(api_key=uuid4().hex, model="mock", timeout_seconds=2, max_retries=0)
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post("https://api.deepseek.com/chat/completions")
        for version in ("self_author_input_v3", "self_chapter_v3"):
            content = json.dumps({"version": version, "key": key, "body": body})
            route.respond(200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}]})
            if version == "self_author_input_v3":
                with pytest.raises(SelfRefusalError, match="contract:wrong_version"):
                    await ll.send_self(provider, request, limit_bytes=request.input_bytes, record=lambda _: None)
            else:
                result = await ll.send_self(provider, request, limit_bytes=request.input_bytes, record=lambda _: None)
                assert isinstance(result, ll.SelfChapter) and result.key == key and result.body == body
            system, user = json.loads(route.calls.last.request.content)["messages"]
            assert '"version": "self_chapter_v3"' in system["content"]
            payload = json.loads(user["content"])
            assert payload["key"] == key
            if legacy:
                assert payload["version"] == "self_author_input_v3"
            else:
                assert b"self_author_input_v3" not in route.calls.last.request.content
                assert "version" not in payload
            assert ("draft" in payload) == repair
        assert route.call_count == 2


@pytest.mark.parametrize(
    "body", ["Марс в трине к Луне (f1).", "Оппозиция Марса к Сатурну (f2).", "Солнце( f12 )", "К Венере (f3)."]
)
async def test_e29_12_13_reject(body: str) -> None:
    with pytest.raises(SelfRefusalError, match=r"^privacy:internal_reference$"):
        await chapter(body)


@pytest.mark.parametrize(
    "body",
    [
        "Юпитер (F3)",
        "Клавиша (f3).",
        "Луна (фаза 1)",
        "Марс f1",
        "Луна (f01)",
        "Струна (f1), полнолуние (f2).",
        "  Луна (Moon).\n\n" + "Можно иначе. " * 1000,
    ],
    ids=["key", "nonplanet", "phase", "bare", "zero", "suffix", "long"],
)
async def test_e29_12_13_keep(body: str) -> None:
    assert (await chapter(body)).model_dump()["body"] == body


_ANGLES = {
    "core": "разные поступки",
    "impression": "первом знакомстве",
    "perception": "пересмотреть впечатление",
    "emotions": "меняется само чувство",
    "desires": "одинаковых усилиях",
    "action": "цель остаётся прежней",
    "closeness": "цена откровенности",
    "conflict": "могут поддерживать друг друга",
    "blindspots": "промежуточный шаг",
    "potential": "новое применение",
}


@pytest.mark.parametrize("key", [topic.key for topic in SELF_V3])
@pytest.mark.parametrize("repair", [False, True])
async def test_e29_12_14_wire(key: str, repair: bool) -> None:
    packet = self_packet(uuid4(), facts(), ())
    accepted = ll.accept_self(packet, synthesis(packet))
    request = ll.SelfRequest(accepted, key, "self_chapter_v3_wording")
    legacy = ll.SelfRequest(accepted, key, "self_chapter_v3_explicit")
    if repair:
        correction = ll.ChapterRepair("internal_reference")
        request = replace(request, repair=correction)
        legacy = replace(legacy, repair=correction)
    body = "  В сказке речь об овце.\n\nМожно не спешить.  " if repair else "Да."
    provider = DeepSeekProvider(api_key=uuid4().hex, model="mock", timeout_seconds=2, max_retries=0)
    with respx.mock(assert_all_mocked=True) as mock:
        content = json.dumps({"version": "self_chapter_v3", "key": key, "body": body})
        route = mock.post("https://api.deepseek.com/chat/completions").respond(
            200, json={"choices": [{"finish_reason": "stop", "message": {"content": content}}]}
        )
        result = await ll.send_self(provider, request, limit_bytes=request.input_bytes, record=lambda _: None)
        assert isinstance(result, ll.SelfChapter) and result.body == body and route.call_count == 1
        system, user = json.loads(route.calls.last.request.content)["messages"]
    assert request.chapter_prompt == "self_chapter_v3_wording"
    previous, materials = legacy.messages()
    assert user == materials and request.input_bytes > legacy.input_bytes
    guide = system["content"]
    assert guide.startswith(previous["content"].split("Верни целую исправленную главу")[0].rstrip())
    assert "необязательный" in guide.lower() and "ref" in guide and "(f1)" not in guide and "орбис" in guide.lower()
    assert [k for k, angle in _ANGLES.items() if angle in guide] == [key]
    assert ("Верни целую исправленную главу" in guide) == repair


@pytest.mark.parametrize("body", ["Moon", "North Node"])
@pytest.mark.parametrize("repair", [False, True])
def test_e29_12_17_wording(body: str, repair: bool) -> None:
    data = facts() | {f"{body}.sign": "Aries"}
    packet = self_packet(uuid4(), data, ())
    raw = synthesis(packet)
    ref = next(ref for ref, key in packet.refs.items() if key == f"{body}.sign")
    raw["hypotheses"][3]["supports"] = [ref]
    accepted = ll.accept_self(packet, raw)
    request = ll.self_request(accepted, "emotions")
    if repair:
        request = replace(request, repair=ll.ChapterRepair("internal_reference"))
    old, materials = replace(request, chapter_prompt="self_chapter_v3_depth").messages()
    system, user = request.messages()
    previous = json.loads(materials["content"])
    assert previous.pop("version") == "self_author_input_v3"
    assert json.loads(user["content"]) == previous
    assert any(f.get("body") == body and f.get("value") == "Aries" for f in json.loads(user["content"])["facts"])
    assert "в Овне" not in old["content"] and "в Овне" in system["content"]
    assert "в Овне" not in ll.self_request(accepted, "perception").messages()[0]["content"]
    assert (
        check_self_prose("В сказке речь об овце. Луна в Овне." if body == "Moon" else "Узел в Овне.", packet.rows) == ()
    )


@pytest.mark.parametrize("key", [topic.key for topic in SELF_V3])
@pytest.mark.parametrize("repair", [False, True])
def test_e29_12_20_wire(key: str, repair: bool) -> None:
    packet = self_packet(uuid4(), facts(), ())
    request = ll.self_request(ll.accept_self(packet, synthesis(packet)), key)
    if repair:
        request = replace(request, repair=ll.ChapterRepair("internal_reference", draft="Черновик."))
    old = replace(request, chapter_prompt="self_chapter_v3_wording")
    prior, original = old.messages()
    materials = json.loads(original["content"])
    copied = materials.pop("version")
    assert copied == "self_author_input_v3"
    system, user = request.messages()
    assert copied not in system["content"] and json.loads(user["content"]) == materials
    assert '"version": "self_chapter_v3"' in system["content"]
    assert system["content"].split("Ответь на вопрос")[1] == prior["content"].split("Ответь на вопрос")[1]
    assert request.input_bytes < old.input_bytes
