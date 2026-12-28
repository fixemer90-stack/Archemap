"""Private Self editorial candidates. Never mutate accepted chapters."""

import hashlib
import json
from dataclasses import dataclass
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.modules.astrotype_v2.llm_segments import AcceptedSelf
from app.modules.astrotype_v2.report_assembler import check_manuscript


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
            "self_edit_v1",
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
