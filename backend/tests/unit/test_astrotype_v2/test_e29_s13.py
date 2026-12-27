import pytest

from app.config import Settings


def test_e29_13_01_write_requires_explicit_opt_in(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("SELF_V3_WRITE_ENABLED", raising=False)
    assert Settings(_env_file=None).self_v3_write_enabled is False
    monkeypatch.setenv("SELF_V3_WRITE_ENABLED", "true")
    assert Settings(_env_file=None).self_v3_write_enabled is True
