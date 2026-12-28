# ruff: noqa: RUF001
import json
from typing import Final
from uuid import uuid4

import pytest
from tests.unit.test_astrotype_v2.test_e29_s06 import facts
from tests.unit.test_astrotype_v2.test_e30_s01 import portrait

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import self_editor as ed
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.astrotype_v2.segment_validation import SelfRefusalError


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
