"""The versioned resource is identical to the approved text contract."""

import re
from pathlib import Path

from app.modules.tarot.prompts import _blocks


def test_current_prompt_grounds_the_reading_in_tarot_not_the_natal_chart() -> None:
    blocks = _blocks()
    assert "Ведите трактовку от карт" in blocks["common"]
    assert "не более одного короткого наблюдения на весь текст" in blocks["common"]
    assert "без названий планет, знаков, домов и аспектов" in blocks["common"]
    assert "натальный контекст можно не упоминать" in blocks["daily"]


def test_prompt_resource_matches_all_five_approved_blocks() -> None:
    repo = Path(__file__).resolve().parents[3]
    contract = repo / "docs/features/E27-tarot/PROMPTS.md"
    expected = re.findall(r"^```text\n(.*?)\n```$", contract.read_text(encoding="utf-8"), re.M | re.S)
    assert len(expected) == 5
    assert _blocks() == dict(zip(("common", "single", "situation", "relationship", "daily"), expected, strict=True))
