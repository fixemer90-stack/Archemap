"""Bind S09 shared wire examples to the routes mounted by the real application."""

import json
from pathlib import Path
from typing import Any

import pytest

from app.main import app
from app.modules.tarot import schemas

EXAMPLES = json.loads(
    (Path(__file__).resolve().parents[3] / "contracts/fixtures/tarot/read-contract-v1.json").read_bytes()
)


def check_example(container: dict[str, Any], model: type[schemas.TarotDTO], example: str) -> None:
    ref = container["content"]["application/json"]["schema"]["$ref"]
    assert ref == f"#/components/schemas/{model.__name__}"
    schema = app.openapi()["components"]["schemas"][model.__name__]
    data = EXAMPLES[example]
    assert set(schema.get("required", [])) <= data.keys() <= schema["properties"].keys()
    assert model.model_validate(data).model_dump(mode="json", exclude_unset=True) == data


@pytest.mark.parametrize(
    ("path", "request_model", "response_model", "example"),
    [
        ("overview", None, schemas.Overview, "overview"),
        ("readings/{reading_id}", None, schemas.Reading, "reading"),
        ("context/confirm", schemas.Confirm, schemas.Confirmed, "confirmed"),
        ("readings", schemas.Create, schemas.Reading, "reading"),
        ("daily", schemas.Daily, schemas.Reading, "daily_reading"),
    ],
)
def test_admission_contract(
    path: str, request_model: type[schemas.TarotDTO] | None, response_model: type[schemas.TarotDTO], example: str
) -> None:
    operation = app.openapi()["paths"][f"/api/v1/tarot/{path}"]["post" if request_model else "get"]
    assert {"HTTPBearer": []} in operation["security"]
    if request_model:
        assert operation["requestBody"]["required"]
        check_example(operation["requestBody"], request_model, request_model.__name__.lower())
    responses = operation["responses"]
    check_example(responses["200"], response_model, example)
    if path in {"readings", "daily"}:
        key = next(p for p in operation["parameters"] if p["name"] == "Idempotency-Key")
        assert key["in"] == "header" and key["required"] and key["schema"]["format"] == "uuid"
        check_example(responses["202"], response_model, example)
        check_example(responses["409"], schemas.TarotError, "error")
        assert EXAMPLES[example]["state"] == "queued"
        assert EXAMPLES[example]["kind"] == ("daily" if path == "daily" else "question")
