"""The versioned resource is identical to the approved text contract."""

import re
from pathlib import Path

from app.modules.tarot.prompts import _blocks


def test_prompt_resource_matches_all_five_approved_blocks() -> None:
    repo = Path(__file__).resolve().parents[3]
    contract = repo / "docs/features/E27-tarot/PROMPTS.md"
    expected = re.findall(r"^```text\n(.*?)\n```$", contract.read_text(encoding="utf-8"), re.M | re.S)
    assert len(expected) == 5
    assert _blocks() == dict(zip(("common", "single", "situation", "relationship", "daily"), expected, strict=True))
