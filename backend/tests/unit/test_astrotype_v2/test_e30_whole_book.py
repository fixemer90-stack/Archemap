# Russian prose fixtures.
# ruff: noqa: RUF001
import json
from uuid import uuid4

import httpx
import pytest
import respx
from scripts import e30_whole_book as whole
from tests.unit.test_astrotype_v2.test_e29_s06 import facts

from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.llm.providers.deepseek import DeepSeekProvider

KEYS = [k for part in five.PARTS for k in five.keys(part)]
TEXT = {k: f"  Наблюдение {i}.\nВторая строка.  " for i, k in enumerate(KEYS)}
URL = "https://api.deepseek.com/chat/completions"


def answer(data: object, finish: str = "stop") -> httpx.Response:
    return httpx.Response(200, json={"choices": [{"finish_reason": finish, "message": {"content": json.dumps(data)}}]})


async def test_whole_book_wire() -> None:
    packet = self_packet(uuid4(), facts(False) | {"name": "PrivateName"}, ("Moon.house",))
    provider = DeepSeekProvider(api_key="mock", model="mock", timeout_seconds=5, max_retries=0)
    study = "Приватное исследование."
    with respx.mock() as http:
        route = http.post(URL).mock(
            side_effect=[
                answer({"portrait": study}),
                answer({"sections": dict(reversed(TEXT.items()))}),
                answer(TEXT),
            ]
        )
        for research in (True, False):
            result = await whole.generate(provider, packet, research=research)
            assert list(result.items()) == list(TEXT.items())
            assert route.call_count == (2 if research else 3)
        messages = [json.loads(c.request.content)["messages"] for c in route.calls]
    assert "PrivateName" not in str(messages)
    assert messages[1][0] == messages[2][0]
    assert json.dumps({"sections": dict.fromkeys(KEYS, "…")}, ensure_ascii=False) in messages[1][0]["content"]
    data = five.context(packet)
    assert [json.loads(m[1]["content"]) for m in messages] == [
        {k: v for k, v in data.items() if k != "book"},
        {**data, "research": study},
        data,
    ]


@pytest.mark.parametrize(
    ("payload", "finish", "error"),
    [
        ({"sections": TEXT}, "length", "incomplete"),
        ({"sections": dict(list(TEXT.items())[:-1])}, "stop", "self_chapter_set"),
        ({"sections": {**TEXT, "potential": "  "}}, "stop", "self_chapter_empty"),
        ({"portrait": "  "}, "stop", "invalid_study"),
    ],
)
async def test_whole_book_stops(payload: dict[str, object], finish: str, error: str) -> None:
    provider = DeepSeekProvider(api_key="mock", model="mock", timeout_seconds=5, max_retries=0)
    with respx.mock() as http:
        route = http.post(URL).mock(return_value=answer(payload, finish))
        with pytest.raises(ValueError, match=error):
            await whole.generate(provider, self_packet(uuid4(), facts(), ()), research="portrait" in payload)
        assert route.call_count == 1
