"""Exercise the direct chapter experiment through intercepted HTTP only."""

import json
from uuid import uuid4

import httpx
import pytest
import respx
from scripts import e30_direct_chapters as direct
from tests.unit.test_astrotype_v2.test_e29_s06 import facts
from tests.unit.test_astrotype_v2.test_e30_whole_book import TEXT, URL, answer

from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.segment_inputs import self_packet
from app.modules.llm.providers.deepseek import DeepSeekProvider


@pytest.mark.parametrize("failure", ["", "length", "missing"])
async def test_direct_sequence(failure: str) -> None:
    packet = self_packet(uuid4(), facts(False) | {"name": "PrivateName"}, ("Moon.house",))
    provider = DeepSeekProvider(api_key="mock", model="mock", timeout_seconds=5, max_retries=0)
    previous: dict[str, str] = {}

    def respond(request: httpx.Request) -> httpx.Response:
        part = five.PARTS[len(previous) // 2]
        ms = json.loads(request.content)["messages"]
        assert json.loads(ms[1]["content"]) == {**five.context(packet), "key": part, "previous_sections": previous}
        assert "PrivateName" not in str(ms)
        pair = {k: TEXT[k] for k in five.keys(part)}
        previous.update(pair)
        if failure and part == "part3":
            if failure == "missing":
                pair.popitem()
            return answer({"sections": pair}, "length" if failure == "length" else "stop")
        return answer({"sections": pair})

    with respx.mock() as http:
        route = http.post(URL).mock(side_effect=respond)
        if failure:
            with pytest.raises(ValueError, match="incomplete" if failure == "length" else "self_chapter_set"):
                await direct.generate(provider, packet)
            assert route.call_count == 3
        else:
            assert list((await direct.generate(provider, packet)).items()) == list(TEXT.items())
            assert route.call_count == 5
