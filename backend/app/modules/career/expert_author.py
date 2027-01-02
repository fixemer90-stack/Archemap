# ruff: noqa: RUF001
"""One Career manuscript per request, independent of editing and publication."""

from collections.abc import Callable, Sequence
from typing import Final, Literal, Protocol

from pydantic import BaseModel, ConfigDict, Field

from app.modules.astrotype_v2.models import NatalChart, NatalFact, NatalHouse
from app.modules.career.expert_input import build_career_expert_messages
from app.modules.career.questionnaire import CareerQuestionnaireCompleted
from app.modules.llm.exceptions import LLMError

PROMPT_VERSION: Final = "career_expert_author_v1"
_BRIEF = """Напиши цельный личный карьерный разбор. Пиши естественно по-русски, обращаясь к читателю на «вы».
Свяжи особенности натальной карты с тем, что человек рассказал в анкете о своей работе, целях и ограничениях.
Объясни, как ты пришёл к своим выводам. Учитывай точность расчётов, не выдавай гипотезы за факты биографии.
Предложи реалистичные шаги, которые помогут человеку проверить рекомендации на практике.
Выводы, темы и их порядок выбери самостоятельно. Обозначь заголовки в Markdown (# название, ## главы,
### подразделы), чтобы по ним можно было собрать оглавление. Верни только рукопись."""


class _AuthorResult(BaseModel):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)
    prompt_version: Literal["career_expert_author_v1"] = PROMPT_VERSION


class Manuscript(_AuthorResult):
    status: Literal["completed"] = "completed"
    body: str = Field(repr=False)


class Incomplete(_AuthorResult):
    status: Literal["partial", "unknown"] = "unknown"
    partial: str | None = Field(default=None, repr=False)


class AuthorTransport(Protocol):
    max_retries: int

    async def send_messages(
        self,
        *,
        messages: list[dict[str, str]],
        schema: type[Manuscript],
        decode: Callable[[object], Manuscript],
        markdown: bool,
    ) -> Manuscript: ...


class _NotCompletedError(ValueError):
    """Exit the decoder before the adapter marks the attempt accepted."""

    def __init__(self, result: Incomplete) -> None:
        super().__init__("incomplete_career_author")
        self.result = result


def _decode(response: object) -> Manuscript:
    if not isinstance(response, dict) or response.get("error") is not None:
        raise _NotCompletedError(Incomplete())
    choices = response.get("choices")
    if not isinstance(choices, list) or len(choices) != 1 or not isinstance(choices[0], dict):
        raise _NotCompletedError(Incomplete())
    choice = choices[0]
    message = choice.get("message")
    if not isinstance(message, dict) or message.get("refusal"):
        raise _NotCompletedError(Incomplete())
    body = message.get("content")
    if not isinstance(body, str) or not body.strip():
        raise _NotCompletedError(Incomplete())
    finish = choice.get("finish_reason")
    if finish == "stop":
        return Manuscript(body=body)
    if finish in ("length", "content_filter"):
        raise _NotCompletedError(Incomplete(status="partial", partial=body))
    raise _NotCompletedError(Incomplete(partial=body))


async def send_career_author(
    transport: AuthorTransport,
    *,
    chart: NatalChart,
    facts: Sequence[NatalFact],
    houses: Sequence[NatalHouse],
    answers: CareerQuestionnaireCompleted,
) -> Manuscript | Incomplete:
    if transport.max_retries != 0:
        raise ValueError("career_author_requires_zero_retries")
    messages = build_career_expert_messages(chart=chart, facts=facts, houses=houses, answers=answers)
    return await send_frozen_author(transport, messages)


async def send_frozen_author(transport: AuthorTransport, packet: list[dict[str, str]]) -> Manuscript | Incomplete:
    if transport.max_retries != 0:
        raise ValueError("career_author_requires_zero_retries")
    messages = [dict(message) for message in packet]
    messages[0]["content"] += "\n\n" + _BRIEF
    try:
        return await transport.send_messages(messages=messages, schema=Manuscript, markdown=True, decode=_decode)
    except _NotCompletedError as exc:
        return exc.result
    except (LLMError, TimeoutError):
        return Incomplete()
