import json
from uuid import uuid4

from tests.unit.test_astrotype_v2.test_e29_s06 import facts, synthesis

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2.segment_inputs import self_packet


def test_e29_12_08_version() -> None:
    packet = self_packet(uuid4(), facts(), ())
    accepted = ll.accept_self(packet, synthesis(packet))
    request = ll.self_request(accepted, "core")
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
