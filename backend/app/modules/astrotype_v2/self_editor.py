"""Private Self editorial candidates. Never mutate accepted chapters."""

import hashlib
import json
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.modules.astrotype_v2 import self_five as five
from app.modules.astrotype_v2.llm_segments import AcceptedSelf
from app.modules.astrotype_v2.report_assembler import check_manuscript, load_self_original
from app.modules.astrotype_v2.self_portrait import portrait_context
from app.modules.astrotype_v2.self_prompts_v3 import EDITOR_V1, EDITOR_V2, portrait_format
from app.modules.llm.providers.deepseek import DeepSeekProvider


class Change(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)
    key: str
    before: str = Field(min_length=1)
    after: str


class Edit(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)
    version: Literal["self_edit_v1"]
    changes: list[Change]


@dataclass(frozen=True, slots=True, repr=False)
class Manuscript:
    edition_id: UUID
    accepted: AcceptedSelf
    bodies: tuple[tuple[str, str], ...]

    @classmethod
    def freeze(cls, edition_id: UUID, accepted: AcceptedSelf, bodies: dict[str, str]) -> "Manuscript":
        check_manuscript(accepted, bodies)
        return cls(edition_id, accepted, tuple((k, bodies[k]) for k in accepted.plan.keys))

    @property
    def digest(self) -> str:
        data = (
            "self_edit_v1:portrait2" if self.accepted.revised else "self_edit_v1",
            str(self.edition_id),
            str(self.accepted.packet.snapshot_id),
            self.accepted.synthesis_json,
            self.bodies,
        )
        return hashlib.sha256(json.dumps(data, ensure_ascii=False, separators=(",", ":")).encode()).hexdigest()

    def apply(self, edit: Edit, expected: str) -> dict[str, str]:
        if self.digest != expected:
            raise ValueError("stale_manuscript")
        original = dict(self.bodies)
        spans: dict[str, list[tuple[int, int, str]]] = {}
        for change in edit.changes:
            body = original.get(change.key, "")
            start = body.find(change.before)
            if start < 0 or body.find(change.before, start + 1) >= 0:
                raise ValueError("edit_not_unique")
            spans.setdefault(change.key, []).append((start, start + len(change.before), change.after))
        candidate = original.copy()
        for key, parts in spans.items():
            cursor = 0
            pieces: list[str] = []
            for start, end, replacement in sorted(parts):
                if start < cursor:
                    raise ValueError("edit_overlap")
                pieces.extend((original[key][cursor:start], replacement))
                cursor = end
            candidate[key] = "".join(pieces) + original[key][cursor:]
            if "\x00" in candidate[key] or not candidate[key].strip():
                raise ValueError("invalid_edit_text")
            candidate[key].encode("utf-8")
        check_manuscript(self.accepted, candidate)
        return candidate


@dataclass(frozen=True, slots=True, repr=False)
class Decision:
    digest: str
    patch: Edit
    bodies: tuple[tuple[str, str], ...]


def _decode(response: object) -> Edit:
    choices = response.get("choices") if isinstance(response, dict) else None
    choice = choices[0] if isinstance(choices, list) and choices else None
    if not isinstance(choice, dict) or choice.get("finish_reason") != "stop":
        raise ValueError("incomplete")
    message = choice.get("message")
    content = message.get("content") if isinstance(message, dict) else None
    if isinstance(content, str):
        try:
            return Edit.model_validate(json.loads(content))
        except (ValueError, RecursionError):
            pass
    raise ValueError("invalid_editor_response")


def editor_messages(source: Manuscript) -> list[dict[str, str]]:
    if Manuscript.freeze(source.edition_id, source.accepted, dict(source.bodies)) != source:
        raise ValueError("stale_manuscript")
    data = five.study_context(source.accepted) if source.accepted.five else portrait_context(source.accepted)
    data["chapters"] = [
        dict(key=k, title=row.topic.title, body=b)
        for (k, b), row in zip(source.bodies, source.accepted.plan.chapters, strict=True)
    ]
    if source.accepted.five:
        return five.messages("edit", data, person=source.accepted.person, named=source.accepted.named)
    prompt = portrait_format(EDITOR_V2, data["facts"]) if source.accepted.revised else EDITOR_V1
    return [
        {"role": "system", "content": prompt},
        {
            "role": "user",
            "content": json.dumps(data, ensure_ascii=False, allow_nan=False, sort_keys=True, separators=(",", ":")),
        },
    ]


async def review(provider: DeepSeekProvider, source: Manuscript, *, limit_bytes: int) -> Decision:
    if provider.max_retries != 0:
        raise ValueError("self_provider_policy")
    messages = editor_messages(source)
    if (
        type(limit_bytes) is not int
        or len(json.dumps(messages, ensure_ascii=False, separators=(",", ":")).encode()) > limit_bytes
    ):
        raise ValueError("self_context_exceeded")
    digest = source.digest
    patch = await provider.send_messages(messages=messages, schema=Edit, decode=_decode)
    return Decision(digest, patch, tuple(source.apply(patch, digest).items()))


async def load_manuscript(db: AsyncSession, *, user_id: UUID, profile_id: UUID, edition_id: UUID) -> Manuscript:
    accepted, original = await load_self_original(db, user_id=user_id, profile_id=profile_id, edition_id=edition_id)
    if accepted.five:
        five.study_context(accepted)
    else:
        portrait_context(accepted)
    return Manuscript.freeze(edition_id, accepted, {row["key"]: row["body"] for row in original["sections"]})
