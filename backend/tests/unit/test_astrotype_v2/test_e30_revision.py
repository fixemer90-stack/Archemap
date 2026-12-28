# ruff: noqa: RUF001
import json
from typing import Final
from uuid import uuid4

import pytest
import respx
from tests.unit.test_astrotype_v2.test_e29_s06 import facts
from tests.unit.test_astrotype_v2.test_e30_s01 import portrait

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import self_editor as ed
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.astrotype_v2.segment_validation import SelfRefusalError, check_self_prose
from app.modules.llm.providers.deepseek import DeepSeekProvider


def response(body: str) -> dict[str, object]:
    content = json.dumps(dict(version="self_chapter_v3", key="action", body=body))
    return {"choices": [{"finish_reason": "stop", "message": {"content": content.replace(r"\n", "\n")}}]}


def test_first_portrait_control() -> None:
    packet = self_packet(uuid4(), facts(), ())
    old: Final = "self_chapter_v3_portrait"
    accepted = ll.accept_self(packet, portrait(packet), prompt=old)
    source = ed.Manuscript.freeze(uuid4(), accepted, {k: f"Текст {k}" for k in accepted.plan.keys})
    assert "в Овне" not in ll.SelfRequest(packet, None, old).messages()[0]["content"]
    action = ll.SelfRequest(accepted, "action", old).messages()[0]["content"]
    assert "в Овне" in action and "обратимая проба" in action
    assert "в Овне" not in ed.editor_messages(source)[0]["content"]
    with pytest.raises(SelfRefusalError, match="invalid_json"):
        ll.decode_self_chapter(response("Раз.\n\nДва."), "action")
    assert ll.decode_self_chapter(response("Раз."), "action").body == "Раз."


@pytest.mark.parametrize("sign", ["Aries", "Gemini"])
def test_revision_across_stages(sign: str) -> None:
    packet = self_packet(uuid4(), facts() | {"Venus.sign": sign}, ())
    prompt: Final = "self_chapter_v3_portrait2"
    accepted = ll.accept_self(packet, portrait(packet), prompt=prompt)
    source = ed.Manuscript.freeze(uuid4(), accepted, {k: f"Текст {k}" for k in accepted.plan.keys})
    requests = {k: ll.SelfRequest(accepted, k, prompt).messages() for k in accepted.plan.keys}
    synthesis = ll.SelfRequest(packet, None, prompt).messages()
    editor = ed.editor_messages(source)
    for messages in [synthesis, *requests.values(), editor]:
        instruction = messages[0]["content"]
        assert ("в Овне" in instruction) == (sign == "Aries")
        assert r"\n" in instruction
        assert "обратимая проба" not in instruction and "путь к ней закрыт" not in instruction
    assert "наблюдаемое различие" in synthesis[0]["content"]
    assert "критерий ценности" in requests["desires"][0]["content"]
    assert "момент перехода" in requests["action"][0]["content"]
    assert "по-новому" in requests["potential"][0]["content"]
    assert "смысловой разрыв" in editor[0]["content"]
    old = ll.accept_self(packet, portrait(packet), prompt="self_chapter_v3_portrait")
    for key, messages in requests.items():
        assert messages[1] == ll.SelfRequest(old, key, "self_chapter_v3_portrait").messages()[1]
    with pytest.raises(ValueError, match="self_synthesis_mismatch"):
        ll.SelfRequest(old, "action", prompt).messages()


async def test_literal_paragraphs_single_send() -> None:
    prompt: Final = "self_chapter_v3_portrait2"
    packet = self_packet(uuid4(), facts(), ())
    accepted = ll.accept_self(packet, portrait(packet), prompt=prompt)
    request = ll.SelfRequest(accepted, "action", prompt)
    provider = DeepSeekProvider(api_key="mock", model="mock", timeout_seconds=2, max_retries=0)
    body = '  Он говорит: "Да".\n\nЗатем \\ путь.\n\nЕщё шаг.  '
    with respx.mock(assert_all_mocked=True) as mock:
        route = mock.post("https://api.deepseek.com/chat/completions").respond(200, json=response(body))
        chapter = await ll.send_self(provider, request, limit_bytes=request.input_bytes, record=lambda _: pytest.fail())
        assert isinstance(chapter, ll.SelfChapter) and chapter.body == body
        assert route.call_count == 1


@pytest.mark.parametrize(
    ("raw", "reason"),
    [
        ('{"version":"self_chapter_v3","key":"action","body":"A\nB\t"}', "invalid_json"),
        ('{"version":"self_chapter_v3","key":"ac\ntion","body":"A\nB"}', "invalid_json"),
        ('{"version":"self_chapter_v3","key":"action","body":"A\nB"', "invalid_json"),
        ('{"version":"other","key":"action","body":"A\nB"}', "wrong_version"),
        ('{"version":"self_chapter_v3","key":"core","body":"A\nB"}', "wrong_key"),
        ('{"version":"self_chapter_v3","key":"action","body":"A\nB\\u0000"}', "invalid_text"),
    ],
)
def test_paragraph_boundaries(raw: str, reason: str) -> None:
    choice = dict(finish_reason="stop", message=dict(content=raw))
    with pytest.raises(SelfRefusalError, match=reason):
        ll.decode_self_chapter({"choices": [choice]}, "action", paragraphs=True)


def test_paragraph_completion_and_privacy() -> None:
    raw = '{"body":"A\r\n\r\nМарс (f1)", "key":"action", "version":"self_chapter_v3"}'
    choice = dict(finish_reason="stop", message=dict(content=raw))
    chapter = ll.decode_self_chapter({"choices": [choice]}, "action", paragraphs=True)
    assert chapter.body == "A\r\n\r\nМарс (f1)"
    with pytest.raises(SelfRefusalError, match="internal_reference"):
        check_self_prose(chapter.body, self_packet(uuid4(), facts(), ()).rows)
    with pytest.raises(SelfRefusalError, match="incomplete"):
        ll.decode_self_chapter({"choices": [dict(choice, finish_reason="length")]}, "action", paragraphs=True)
