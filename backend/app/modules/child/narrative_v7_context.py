"""Process-local proof of pair verification, never part of the provider contract."""

import hmac
import json
import secrets
from uuid import UUID

from app.modules.child.guidance_facts import ChildGuidanceFacts

_KEY = secrets.token_bytes(32)


class VerifiedPairContext(str):
    __slots__ = ("_seal",)
    _seal: bytes


def _seal(body: str, facts: ChildGuidanceFacts, artifact_generation_id: UUID | None, prompt_version: str) -> bytes:
    # to_payload includes child and parent IDs but omits generation, age stage and input hash.
    binding = (
        body,
        prompt_version,
        facts.to_payload(),
        facts.input_hash,
        facts.age_stage,
        str(facts.generation_id),
        str(artifact_generation_id or facts.generation_id),
    )
    return hmac.digest(_KEY, json.dumps(binding, sort_keys=True, ensure_ascii=False).encode(), "sha256")


def _bind_verified_pair(
    body: str, facts: ChildGuidanceFacts, artifact_generation_id: UUID | None, prompt_version: str
) -> VerifiedPairContext:
    context = VerifiedPairContext(body)
    context._seal = _seal(body, facts, artifact_generation_id, prompt_version)
    return context


def matches_verified_pair(
    context: str | None, facts: ChildGuidanceFacts, artifact_generation_id: UUID | None, prompt_version: str
) -> bool:
    if type(context) is not VerifiedPairContext:
        return False
    seal = getattr(context, "_seal", None)
    return type(seal) is bytes and hmac.compare_digest(
        seal, _seal(context, facts, artifact_generation_id, prompt_version)
    )
