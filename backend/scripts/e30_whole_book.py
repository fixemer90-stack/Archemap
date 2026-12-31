"""Isolated whole-book experiment for E30. No job or publication writes."""

# ruff: noqa: RUF001
import json

from pydantic import BaseModel, ConfigDict, model_validator

from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.llm_segments import _input_bytes
from app.modules.astrotype_v2.report_assembler import check_self_bodies
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from app.modules.llm.providers.deepseek import DeepSeekProvider

KEYS = tuple(k for part in five.PARTS for k in five.keys(part))
STUDY = (
    "Исследуй натальную карту целиком. Самостоятельно выбери значимые наблюдения и связи между ними. "
    "Рассмотри их возможные проявления в опыте человека, другие прочтения и пределы точности. "
    "Это приватное исследование. Верни JSON с полем portrait — строкой с результатом."
)
BOOK = (
    "Напиши целиком связную книгу о человеке по оглавлению book. Обращайся на «вы», говори просто и бережно, "
    "как внимательный опытный психолог. Предмет книги — человек, астрология — инструмент интерпретации. "
    "Самостоятельно выбери, что существенно именно здесь и как раскрыть это от начала до конца. "
    "Интерпретации — гипотезы, которые читатель может сопоставить со своим опытом. "
    "Нехватка данных ограничивает точность, а не характеризует человека. "
    "Верни JSON с объектом sections, где каждому ключу подраздела соответствует полный текст без заголовка: "
    + json.dumps({"sections": {k: "…" for k in KEYS}}, ensure_ascii=False)
)


class Book(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")
    sections: dict[str, str]

    @model_validator(mode="before")
    @classmethod
    def accept_flat_book(cls, raw: object) -> object:
        # Trial 11 returned the exact inner object shown in the original example.
        if isinstance(raw, dict) and raw.keys() == set(KEYS):
            return {"sections": raw}
        return raw


async def generate(provider: DeepSeekProvider, packet: SelfPacket, *, research: bool) -> dict[str, str]:
    if provider.max_retries != 0:
        raise ValueError("disable_provider_retries")

    async def send[T: BaseModel](task: str, data: dict[str, object], schema: type[T]) -> T:
        messages = [
            {"role": "system", "content": task + five.COMMON},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))},
        ]
        if _input_bytes(messages) > 160000:
            raise ValueError("self_context_exceeded")
        return await provider.send_messages(messages=messages, schema=schema, decode=lambda r: five.decode(r, schema))

    data = five.context(packet)
    if research:
        study = await send(STUDY, {k: v for k, v in data.items() if k != "book"}, five.Research)
        data["research"] = five.private(study.portrait, packet)
    result = await send(BOOK, data, Book)
    check_self_bodies(packet, KEYS, result.sections)
    return {k: result.sections[k] for k in KEYS}
