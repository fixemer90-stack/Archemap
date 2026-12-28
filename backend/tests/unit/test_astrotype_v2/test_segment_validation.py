"""Only historical redaction remains for Self V2."""

from app.modules.astrotype_v2 import segment_validation


def test_archive_redaction_does_not_apply_generation_checks() -> None:
    assert not hasattr(segment_validation, "validate_segment_output_v2")
    assert segment_validation.public_legacy_prose("Short. user_id=private") == "Short. …"
