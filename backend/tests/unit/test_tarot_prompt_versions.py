from hashlib import sha256

from app.modules.tarot import prompts


def test_new_readings_ground_the_story_without_rewriting_pinned_prompts() -> None:
    for version, digest in {
        "tarot-text-v2": "c1b4d1dd320ff286b488cd3f08cad86333e811e38d35edd1d9ddb3c7bad40bcc",
        "tarot-text-v4": "4190a0b3138fe3b487be185968654c2d60c49eca85790cf411d6f9202fabf899",
        "tarot-text-v3": "aa90552e9aa656cb677f565405125f700db12a53fe8dff52f0c62267a191d38d",
    }.items():
        assert prompts._blocks(version)
        assert sha256((prompts._RESOURCES / f"{version}.json").read_bytes()).hexdigest() == digest
    assert prompts.PROMPT_VERSION == "tarot-text-v5"
    assert "не превращайте сюжет карты" in prompts._blocks()["common"]
    common = prompts._blocks()["common"]
    assert "не достраивайте биографию" in common
    assert "замените иноязычные вставки" in common
