"""Tarot DTOs are strict about fields without rewriting user text."""

import json
from pathlib import Path
from uuid import uuid4

import pytest
from pydantic import ValidationError

from app.modules.tarot import schemas


def test_shared_contract_fixture() -> None:
    repo = Path(__file__).resolve().parents[3]
    contract = json.loads((repo / "contracts/fixtures/tarot/read-contract-v1.json").read_bytes())
    models: dict[str, type[schemas.TarotDTO]] = {
        "create": schemas.Create,
        "daily": schemas.Daily,
        "retry": schemas.Retry,
        "overview": schemas.Overview,
        "reading": schemas.Reading,
        "error": schemas.TarotError,
    }
    for key, model in models.items():
        loaded = model.model_validate(contract[key])
        assert loaded.model_dump(mode="json", exclude_unset=True) == contract[key]


@pytest.mark.parametrize("extra", ["user_id", "cards", "reversed", "time", "day_msk"])
def test_forbidden_fields_are_not_accepted(extra: str) -> None:
    with pytest.raises(ValidationError):
        schemas.Create.model_validate({"question": "Точный вопрос", "spread": "single", extra: str(uuid4())})
    with pytest.raises(ValidationError):
        schemas.Daily.model_validate({extra: str(uuid4())})


@pytest.mark.parametrize("question", ["", " \t\n", "Bad\0string", "\ud800", 7])
def test_invalid_question_rejected(question: object) -> None:
    with pytest.raises(ValidationError):
        schemas.Create.model_validate({"question": question, "spread": "single"})


def test_boolean_or_string_is_not_an_attempt_number() -> None:
    for n in (False, True, "1", 0):
        with pytest.raises(ValidationError):
            schemas.Retry.model_validate({"expected_attempt": n})
