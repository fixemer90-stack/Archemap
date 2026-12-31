"""Frozen behavior before the independent proof_v1 experiment."""

import pytest
from tests.unit.test_astrotype_v2.test_e30_editor import change, manuscript

from app.modules.astrotype_v2.self_editor import Edit


def test_legacy_repeated_quote_is_not_guessed() -> None:
    source = manuscript()
    original = source.bodies
    edit = Edit(version="self_edit_v1", changes=[change("шаг", "выбор")])
    with pytest.raises(ValueError, match="edit_not_unique"):
        source.apply(edit, source.digest)
    assert source.bodies == original
    edit = Edit(version="self_edit_v1", changes=[change("Ещё шаг", "Новый шаг")])
    assert "Новый шаг" in source.apply(edit, source.digest)["action"]
