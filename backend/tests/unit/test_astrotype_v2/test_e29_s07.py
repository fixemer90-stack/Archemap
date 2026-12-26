from __future__ import annotations

import json
from uuid import uuid4

import pytest
import respx
from tests.unit.test_astrotype_v2.test_e29_s06 import facts, synthesis

from app.modules.astrotype_v2 import llm_segments as ll
from app.modules.astrotype_v2 import segment_inputs as si
from app.modules.astrotype_v2 import segment_validation as v
from app.modules.llm.providers.deepseek import DeepSeekProvider


async def chapter(
    body: object,
    *,
    key: str = "closeness",
    version: str = "self_chapter_v3",
    finish: str = "stop",
    broken: bool = False,
) -> ll.SelfChapter:
    packet = si.self_packet(uuid4(), facts(), ())
    accepted = ll.accept_self(packet, synthesis(packet))
    request = ll.self_request(accepted, "closeness")
    content = "{" if broken else json.dumps({"version": version, "key": key, "body": body})
    provider = DeepSeekProvider(api_key=uuid4().hex, model="mock", timeout_seconds=2, max_retries=0)
    with respx.mock(assert_all_mocked=True) as mock:
        mock.post("https://api.deepseek.com/chat/completions").respond(
            200, json={"choices": [{"finish_reason": finish, "message": {"content": content}}]}
        )
        output = await ll.send_self(provider, request, limit_bytes=request.input_bytes, record=lambda _: None)
    assert isinstance(output, ll.SelfChapter)
    return output


@pytest.mark.parametrize(
    ("case", "stage", "code"),
    [
        ("broken", "json", "invalid_json"),
        ("version", "contract", "wrong_version"),
        ("key", "contract", "wrong_key"),
        ("type", "contract", "body_type"),
        ("empty", "contract", "empty_body"),
        ("finish", "transport", "incomplete"),
    ],
)
async def test_e29_07_01_envelope(case: str, stage: str, code: str) -> None:
    with pytest.raises(v.SelfRefusalError) as error:
        await chapter(
            {"type": 42, "empty": "  \n"}.get(case, "private example"),
            key="action" if case == "key" else "closeness",
            version="wrong" if case == "version" else "self_chapter_v3",
            finish="length" if case == "finish" else "stop",
            broken=case in ("broken", "finish"),
        )
    assert (error.value.stage, error.value.code) == (stage, code)
    assert "private" not in str(error.value)


async def test_e29_07_01_no_invented_citations() -> None:
    assert (await chapter("Да.")).model_dump() == {"version": "self_chapter_v3", "key": "closeness", "body": "Да."}
