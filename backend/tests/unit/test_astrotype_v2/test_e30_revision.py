# ruff: noqa: RUF001
import json
from uuid import uuid4

import pytest
from tests.unit.test_astrotype_v2.test_e29_s06 import facts
from tests.unit.test_astrotype_v2.test_e30_s01 import portrait

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import self_editor as ed
from app.modules.astrotype_v2.segment_inputs import self_packet


def response(body: str) -> dict[str, object]:
    content = json.dumps(dict(version="self_chapter_v3", key="action", body=body))
    return {"choices": [{"finish_reason": "stop", "message": {"content": content.replace(r"\n", "\n")}}]}


def test_first_portrait_control() -> None:
    packet = self_packet(uuid4(), facts(), ())
    old = "self_chapter_v3_portrait"
    accepted = ll.accept_self(packet, portrait(packet), prompt=old)
    source = ed.Manuscript.freeze(uuid4(), accepted, {k: f"Текст {k}" for k in accepted.plan.keys})
    assert "в Овне" not in ll.SelfRequest(packet, None, old).messages()[0]["content"]
    action = ll.SelfRequest(accepted, "action", old).messages()[0]["content"]
    assert "в Овне" in action and "обратимая проба" in action
    assert "в Овне" not in ed.editor_messages(source)[0]["content"]
    with pytest.raises(ll.SelfRefusalError, match="invalid_json"):
        ll.decode_self_chapter(response("Раз.\n\nДва."), "action")
    assert ll.decode_self_chapter(response("Раз."), "action").body == "Раз."
