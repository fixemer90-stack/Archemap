import pytest
from pydantic import ValidationError

from app.config import Settings
from app.main import app


@pytest.mark.parametrize("app_env", ["development", "test", "staging", "production", "unknown"])
@pytest.mark.parametrize("flag", [None, "false", "true"])
def test_checkout_requires_an_explicit_opt_in(app_env: str, flag: str | None, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("APP_ENV", app_env)
    monkeypatch.setenv("AUTO_VERIFY_EMAIL", "false")
    monkeypatch.delenv("CHECKOUT_ENABLED", raising=False)
    if flag is not None:
        monkeypatch.setenv("CHECKOUT_ENABLED", flag)
    assert Settings(_env_file=None).CHECKOUT_ENABLED is (flag == "true")


def test_malformed_checkout_setting_refuses_startup(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("CHECKOUT_ENABLED", "typo")
    with pytest.raises(ValidationError, match="CHECKOUT_ENABLED"):
        Settings(_env_file=None)


@pytest.mark.parametrize("path", ["/api/v1/payments", "/api/v1/subscriptions/checkout"])
def test_runtime_contract_documents_checkout_pause(path: str) -> None:
    spec = app.openapi()
    schema = spec["paths"][path]["post"]["responses"]["503"]["content"]["application/json"]["schema"]
    payload = spec["components"]["schemas"][schema["$ref"].rsplit("/", 1)[-1]]
    assert set(payload["required"]) == {"detail", "code"}
    assert payload["properties"]["code"]["const"] == "checkout_disabled"
