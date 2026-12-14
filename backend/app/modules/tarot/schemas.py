"""Public Tarot DTOs reject unknown input and exclude private stored fields."""

from datetime import date
from typing import Any, Literal, Self
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictInt,
    StrictStr,
    field_validator,
    model_validator,
)

QuestionSpread = Literal["single", "situation", "relationship"]
SpreadKey = Literal["single", "situation", "relationship", "daily"]
Kind = Literal["question", "daily"]
State = Literal["queued", "running", "ready", "failed"]
ProfileStatus = Literal["ready", "select", "complete", "confirm"]
JournalFilter = Literal["all", "question", "daily", "favorite"]
FailureCode = Literal["queue_timeout", "provider_error", "invalid_output", "outcome_unknown", "source_unavailable"]


class TarotDTO(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Create(TarotDTO):
    question: StrictStr
    spread: QuestionSpread
    profile_id: UUID | None = None
    repeat_of: UUID | None = None

    @field_validator("question")
    @classmethod
    def _question_present(cls, value: str) -> str:
        if not value.strip() or "\0" in value:
            raise ValueError("Invalid question")
        value.encode("utf-8")
        return value


class Daily(TarotDTO):
    profile_id: UUID | None = None


class Retry(TarotDTO):
    expected_attempt: StrictInt = Field(ge=1)


class Confirm(TarotDTO):
    profile_id: UUID


class Confirmed(TarotDTO):
    profile_id: UUID
    status: Literal["ready"] = "ready"


class ProfileOption(TarotDTO):
    id: UUID
    label: StrictStr


class Overview(TarotDTO):
    generation_enabled: StrictBool
    day_msk: date
    resets_at: AwareDatetime
    server_now: AwareDatetime
    profile_status: ProfileStatus
    profiles: list[ProfileOption]
    question_id: UUID | None
    daily_id: UUID | None


class Card(TarotDTO):
    position: StrictInt = Field(ge=1)
    label: StrictStr
    id: StrictStr
    name: StrictStr
    reversed: StrictBool


class Journal(TarotDTO):
    revision: StrictInt = Field(ge=1)
    note: StrictStr | None
    favorite: StrictBool


def public_cards(cards: list[dict[str, Any]]) -> list[dict[str, Any]]:
    return [{key: value for key, value in card.items() if key in Card.model_fields} for card in cards]


class JournalPatch(TarotDTO):
    model_config = ConfigDict(json_schema_extra={"anyOf": [{"required": ["note"]}, {"required": ["favorite"]}]})

    revision: StrictInt = Field(ge=1, le=2_147_483_647)
    note: StrictStr | None = None
    favorite: StrictBool = False  # Omitted fields are excluded from the UPDATE, regardless of the DTO default.

    @model_validator(mode="after")
    def _changes_present(self) -> Self:
        if not self.model_fields_set.intersection({"note", "favorite"}):
            raise ValueError("At least one journal field is required")
        if self.note is not None:
            if "\0" in self.note:
                raise ValueError("Invalid note")
            self.note.encode("utf-8")
        return self


class ReadingView(TarotDTO):
    id: UUID
    kind: Kind
    spread: SpreadKey
    question: StrictStr | None
    day_msk: date
    created_at: AwareDatetime
    cards: list[Card]
    state: State


class Summary(ReadingView):
    favorite: StrictBool


class JournalPage(TarotDTO):
    items: list[Summary]
    next_cursor: str | None


class JournalQuery(TarotDTO):
    filter: JournalFilter = "all"
    limit: int = Field(default=20, ge=1, le=50)
    cursor: str | None = Field(default=None, min_length=1, max_length=256)


class Failure(TarotDTO):
    code: FailureCode
    retry_after: AwareDatetime


class Reading(ReadingView):
    attempt: StrictInt = Field(ge=1)
    body: StrictStr | None
    failure: Failure | None
    journal: Journal


class ErrorDetail(TarotDTO):
    code: str
    action: Literal["select", "complete", "confirm"] | None = None
    profile_id: UUID | None = None
    previous_id: UUID | None = None
    reading_id: UUID | None = None
    resets_at: AwareDatetime | None = None
    retry_after: AwareDatetime | None = None


class TarotError(TarotDTO):
    detail: ErrorDetail
