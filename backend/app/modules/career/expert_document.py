# ruff: noqa: RUF001
"""Replay completed Career proof rounds against one immutable author result."""

from dataclasses import dataclass

from app.modules.astrotype_v2 import self_repair
from app.modules.astrotype_v2.self_calculation_labels import same_chart_term
from app.modules.astrotype_v2.self_markdown import Draft, parse_local, with_title_hint
from app.modules.astrotype_v2.self_proofreading import Correction, language_messages
from app.modules.career.expert_author import Incomplete, Manuscript

VERSION = "career_expert_repair_v1"


@dataclass(frozen=True, repr=False)
class ProofAnswer:
    digest: str
    finish: str | None
    raw: str


@dataclass(frozen=True, repr=False)
class Step:
    digest: str
    stage: str | None = None
    messages: tuple[dict[str, str], ...] = ()
    document: Draft | None = None
    rejected: bool = False


def _technical(change: Correction) -> None:
    """Decline rewrites without rejecting the manuscript or other edits."""
    if change.reason == "accidental_language" and same_chart_term(change.original, change.replacement):
        return
    a, b = (word.casefold().replace("ё", "е").replace(" ", "") for word in (change.original, change.replacement))
    if a == b:
        return
    if len(a) > len(b):
        a, b = b, a
    i = next((k for k in range(len(a)) if a[k] != b[k]), len(a))
    if len(a) + 1 == len(b) and a[i:] == b[i + 1 :]:
        return
    if len(a) == len(b) and (
        a[i + 1 :] == b[i + 1 :] or (a[i : i + 2] == b[i : i + 2][::-1] and a[i + 2 :] == b[i + 2 :])
    ):
        return
    raise ValueError("unsafe_proof_span")


def prepare(source: Manuscript | Incomplete, answers: tuple[ProofAnswer, ...], *, calls: int) -> Step:
    """Return either the next private request or the final document. Never send on replay."""
    if type(calls) is not int or calls not in (2, 3, 4) or len(answers) >= calls:
        raise ValueError("invalid_career_budget")
    if not isinstance(source, Manuscript) or not source.body.strip():
        raise ValueError("incomplete_author")
    doc = parse_local(source.body)
    if not doc.blocks:
        raise ValueError("empty_author")
    for answer in answers:
        if answer.digest != doc.digest:
            raise ValueError("stale_source")
        if answer.finish != "stop" or not isinstance(answer.raw, str):
            raise ValueError("incomplete_proof")
    state = self_repair.replay(doc, tuple(a.raw for a in answers), check_change=_technical)
    if not answers or (state.pending and len(answers) + 1 < calls):
        messages = (
            list(language_messages(source.body, russian=True)) if not answers else self_repair.messages(doc, state)
        )
        messages[0]["content"] += " Не меняйте профессии, рекомендации и смысл карьерного разбора."
        return Step(doc.digest, self_repair.KEYS[len(answers)], tuple(messages))
    return Step(doc.digest, document=with_title_hint(parse_local(state.body), state.hint), rejected=bool(state.issues))
