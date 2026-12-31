"""E30 trial 12: five direct requests, no job or publication writes."""

# ruff: noqa: RUF001
import json

from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.llm_segments import _input_bytes
from app.modules.astrotype_v2.report_assembler import check_self_bodies
from app.modules.astrotype_v2.segment_inputs import SelfPacket
from app.modules.llm.providers.deepseek import DeepSeekProvider
from scripts.e30_whole_book import KEYS, Book

AUTHOR = (
    "Напиши главу key единой книги о человеке по оглавлению book. В previous_sections — уже написанный текст книги. "
    "Обращайся на «вы», говори просто и бережно, как внимательный опытный психолог. "
    "Предмет книги — человек, астрология — инструмент интерпретации. "
    "Самостоятельно выбери, что существенно именно здесь и как раскрыть это от начала до конца. "
    "Интерпретации — гипотезы, которые читатель может сопоставить со своим опытом. "
    "Нехватка данных ограничивает точность, а не характеризует человека. "
    "Верни JSON с объектом sections, где каждому ключу подраздела этой главы соответствует полный текст без заголовка: "
)


async def generate(provider: DeepSeekProvider, packet: SelfPacket) -> dict[str, str]:
    if provider.max_retries != 0:
        raise ValueError("disable_provider_retries")
    source = five.context(packet)
    bodies: dict[str, str] = {}
    for part in five.PARTS:
        keys = five.keys(part)
        example = json.dumps({"sections": dict.fromkeys(keys, "…")}, ensure_ascii=False)
        data = {**source, "key": part, "previous_sections": bodies}
        messages = [
            {"role": "system", "content": AUTHOR + example + five.COMMON},
            {"role": "user", "content": json.dumps(data, ensure_ascii=False, separators=(",", ":"))},
        ]
        if _input_bytes(messages) > 160000:
            raise ValueError("self_context_exceeded")
        pair = await provider.send_messages(messages=messages, schema=Book, decode=lambda r: five.decode(r, Book))
        check_self_bodies(packet, keys, pair.sections)
        bodies.update((k, pair.sections[k]) for k in keys)
    check_self_bodies(packet, KEYS, bodies)
    return bodies
