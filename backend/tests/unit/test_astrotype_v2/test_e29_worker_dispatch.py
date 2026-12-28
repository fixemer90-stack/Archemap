import pytest

from app.config import settings
from workers.celery_app import app


def test_self_worker_registration() -> None:
    app.loader.import_default_modules()
    assert app.conf.beat_schedule["dispatch-self-v3"]["task"] == "self_v3.dispatch"
    for name in ("self_v3.dispatch", "self_v3.generate"):
        assert app.tasks[name].ignore_result
        assert app.tasks[name].max_retries == 0
        assert app.conf.task_routes[name]["queue"] == "celery"


def test_self_provider_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    from workers.tasks.self_dispatch import _provider

    monkeypatch.setattr(settings, "LLM_ENABLED", True)
    monkeypatch.setattr(settings, "LLM_PROVIDER", "deepseek")
    monkeypatch.setattr(settings, "LLM_MODEL", "pinned")
    monkeypatch.setattr(settings, "LLM_API_KEY", "offline")
    monkeypatch.setattr(settings, "LLM_TIMEOUT_SECONDS", 41)
    monkeypatch.setattr(settings, "LLM_MAX_RETRIES", 5)
    provider = _provider()
    assert (provider.model_name, provider.timeout_seconds, provider.max_retries) == ("pinned", 41, 0)
    assert settings.LLM_MAX_RETRIES == 5
    for key, value in (("LLM_PROVIDER", "mock"), ("LLM_API_KEY", ""), ("LLM_ENABLED", False)):
        with monkeypatch.context() as patch:
            patch.setattr(settings, key, value)
            with pytest.raises(ValueError, match="self_provider_unavailable"):
                _provider()
