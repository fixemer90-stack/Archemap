# ruff: noqa: RUF001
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


@pytest.mark.parametrize(
    "text",
    [
        "Венера в Рыбах.",
        "В вашей карте Венера находится в Рыбах.",
        "Ваша Венера не в Овне.",
        "Венера в Овне. Луна в Тельце.",
    ],
)
async def test_e29_07_02_conflict(text: str) -> None:
    with pytest.raises(v.SelfRefusalError, match="fact:contradiction"):
        await chapter(text)


@pytest.mark.parametrize(
    "text",
    [
        "Венера не в Рыбах.",
        "Венера в Овне.",
        "Две минуты или 20 минут?",
        "Представьте человека: Венера в Рыбах.",
        "Если бы ваша Венера была в Рыбах, вы могли бы заметить другое.",
        "Венера в Рыбах?",
        "У партнёра Венера в Рыбах.",
        "«Венера в Рыбах» — пример, а не ваш случай.",
        "Венера в Рыбах или в Овне — это разные варианты.",
    ],
)
async def test_e29_07_02_context(text: str) -> None:
    assert (await chapter(text)).body == text


async def test_e29_07_02_uncertain() -> None:
    out = await chapter("Венера в Рыбах?")
    assert out.review_notes == ("uncertain_attribution",) and "review_notes" not in out.model_dump()


async def test_e29_07_02_relation() -> None:
    with pytest.raises(v.SelfRefusalError, match="fact:contradiction"):
        await chapter("Луна и Марс образуют тригон.")
    for body in (
        "Марс и Луна образуют квадрат.",
        "Луна и Марс не образуют тригон.",
        "Представьте ситуацию:\nВенера в Рыбах.",
    ):
        assert (await chapter(body)).body == body


@pytest.mark.parametrize(
    "marker",
    [
        "placement:",
        "placement:Venus.sign",
        "Venus.sign",
        "a03fbdab93124567_2",
        "[f1]",
        "self_chapter_v3",
        "profile_id=47",
    ],
)
async def test_e29_07_03_leak(marker: str) -> None:
    with pytest.raises(v.SelfRefusalError, match="privacy:internal_reference") as error:
        await chapter(f"В разговоре {marker} легче начать с вопроса.")
    assert marker not in str(error.value)


async def test_e29_07_03_explanation() -> None:
    text = "Ключ к пониманию: Венера в Овне. Первый дом — это не номер квартиры. Нажмите F1."
    assert (await chapter(text)).body == text


@pytest.mark.parametrize(
    "text",
    [
        "Как после развода вы снова научились доверять?",
        "После вашего развода вам стало трудно доверять.",
        "Вы пережили развод.",
        "В детстве вас бросили родители.",
        "У вас клиническая депрессия.",
        "Вам поставили диагноз: депрессия.",
        "Как ваш диагноз повлиял на близость?",
    ],
)
async def test_e29_07_04_assumption(text: str) -> None:
    with pytest.raises(v.SelfRefusalError, match="attribution:unsupported_personal_fact"):
        await chapter(text)


@pytest.mark.parametrize(
    "text",
    [
        "Если вы пережили развод, вам может понадобиться время.",
        "Если отношения заканчиваются, что вам труднее отпустить?",
        "Вы пережили развод?",
        "Возможно, вам трудно доверять.",
        "Развод родителей друга может стать поводом задуматься.",
        "Это не значит, что у вас депрессия.",
        "У вас нет диагноза?",
        "Если бы у вас была депрессия, это нельзя было бы установить по карте.",
        "Как вы относитесь к разводу?",
    ],
)
async def test_e29_07_04_open(text: str) -> None:
    assert (await chapter(text)).body == text


async def test_e29_07_05_voice() -> None:
    short = "  Может быть, пауза для вас — способ подобрать точное слово, а не страх ошибиться.\n"
    long = "\n\n".join(
        f"Разговор {n}. Вы можете быстро заметить перемену тона и всё же не решать за другого, что она означает."
        for n in range(150)
    )
    for body in (short, long):
        output = await chapter(body)
        assert output.body == body == json.loads(output.model_dump_json())["body"]
    packet = si.self_packet(uuid4(), facts(), ())
    request = ll.self_request(ll.accept_self(packet, synthesis(packet)), "closeness")
    assert "Начни с узнаваемой ситуации" not in request.messages()[0]["content"]
    legacy = ll.SelfRequest(request.source, request.key, "self_chapter_v3_initial")
    assert "Начни с узнаваемой ситуации" in legacy.messages()[0]["content"]
    materials = json.loads(legacy.messages()[1]["content"])
    assert materials.pop("version") == "self_author_input_v3"
    assert json.loads(request.messages()[1]["content"]) == materials


def test_e29_07_01_null_is_json_not_chapter() -> None:
    with pytest.raises(v.SelfRefusalError, match="contract:invalid_object"):
        ll.decode_self_chapter({"choices": [{"finish_reason": "stop", "message": {"content": "null"}}]}, "core")


async def test_e29_07_01_broken_transport() -> None:
    provider = DeepSeekProvider(api_key=uuid4().hex, model="mock", timeout_seconds=2, max_retries=0)
    packet = si.self_packet(uuid4(), facts(), ())
    request = ll.self_request(ll.accept_self(packet, synthesis(packet)), "closeness")
    with respx.mock(assert_all_mocked=True) as mock:
        mock.post("https://api.deepseek.com/chat/completions").respond(200, content=b"{bad")
        with pytest.raises(v.SelfRefusalError, match="transport:invalid_response"):
            await ll.send_self(provider, request, limit_bytes=request.input_bytes, record=lambda _: None)


async def test_e29_07_04_do_not_assume_from_word_prefix() -> None:
    text = "Вы пережили развод или просто устали от споров — я этого не знаю."
    assert (await chapter(text)).body == text
