"""Closed vocabulary for Self segment failures, including legacy reads."""

_STAGES = {
    "llm_invalid_json": "parse",
    "llm_truncated_response": "completion",
    "llm_invalid_response": "schema",
    "llm_timeout": "transport",
    "llm_provider_unavailable": "transport",
    "provider_failed": "provider",
    "validation_failed": "validation",
}


def segment_failure(status: str, reason: object) -> dict[str, str] | None:
    if status == "failed_validation":
        code = "validation_failed"
    elif status in {"failed_provider", "failed"}:
        code = (
            reason
            if isinstance(reason, str) and reason in _STAGES and reason != "validation_failed"
            else "provider_failed"
        )
    else:
        return None
    return {"stage": _STAGES[code], "code": code}


def public_error_code(status: str, reason: object) -> str | None:
    failure = segment_failure(status, reason)
    return failure["code"] if failure else None
