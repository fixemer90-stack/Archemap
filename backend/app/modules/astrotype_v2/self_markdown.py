"""Lossless, offline Self draft parser. No renderer or provider dependencies."""

import hashlib
import re
from dataclasses import dataclass, replace
from typing import Annotated

from markdown_it import MarkdownIt
from pydantic import BaseModel, ConfigDict, Field

VERSION = "self_md_v1"
BlockId = Annotated[int, Field(gt=0)]


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, frozen=True, hide_input_in_errors=True)


class Subsection(StrictModel):
    heading_id: BlockId
    body: tuple[BlockId, ...]


class Chapter(Subsection):
    subsections: tuple[Subsection, ...]


class Outline(StrictModel):
    title_id: BlockId | None
    introduction: tuple[BlockId, ...]
    chapters: tuple[Chapter, ...]

    def ids(self) -> tuple[int, ...]:
        ids = [] if self.title_id is None else [self.title_id]
        ids.extend(self.introduction)
        for chapter in self.chapters:
            ids.extend((chapter.heading_id, *chapter.body))
            for sub in chapter.subsections:
                ids.extend((sub.heading_id, *sub.body))
        return tuple(ids)


@dataclass(frozen=True, slots=True, repr=False)
class Block:
    id: int
    kind: str
    start: int
    end: int
    raw: str
    text: str


@dataclass(frozen=True, slots=True, repr=False)
class Draft:
    source_markdown: str
    blocks: tuple[Block, ...]
    outline: Outline
    version: str = VERSION

    @property
    def digest(self) -> str:
        return hashlib.sha256((self.version + "\0" + self.source_markdown).encode()).hexdigest()

    def wire(self) -> list[dict[str, int | str]]:
        return [dict(id=b.id, kind=b.kind, text=b.text) for b in self.blocks]

    @property
    def title(self) -> str:
        key = self.outline.title_id
        return self.blocks[key - 1].text if key else "Натальный портрет личности"

    @property
    def contents(self) -> tuple[tuple[int, str], ...]:
        return tuple((c.heading_id, self.blocks[c.heading_id - 1].text) for c in self.outline.chapters)


def _outline(blocks: tuple[Block, ...]) -> Outline:
    title = 1 if blocks and blocks[0].kind == "h1" and blocks[0].text else None
    starts = [b.id for b in blocks if b.kind == "h2" and b.text]
    starts.append(len(blocks) + 1)
    chapters = []
    for i, start in enumerate(starts[:-1]):
        end = starts[i + 1]
        subs = [b.id for b in blocks[start : end - 1] if b.kind == "h3" and b.text]
        subs.append(end)
        chapters.append(
            Chapter(
                heading_id=start,
                body=tuple(range(start + 1, subs[0])),
                subsections=tuple(
                    Subsection(heading_id=h, body=tuple(range(h + 1, subs[j + 1]))) for j, h in enumerate(subs[:-1])
                ),
            )
        )
    return Outline(title_id=title, introduction=tuple(range(2 if title else 1, starts[0])), chapters=tuple(chapters))


def parse(source: str) -> Draft:
    # Token maps use normalized line numbers. Slice only the original string.
    offsets = [0, *(m.end() for m in re.finditer(r"\r\n?|\n", source)), len(source)]
    tokens = MarkdownIt("commonmark", {"inline_definitions": True}).parse(source)
    blocks: list[Block] = []
    for i, token in enumerate(tokens):
        if token.level or not token.map:
            continue
        a, z = token.map
        start = offsets[a]
        raw = source[start : offsets[z]].rstrip("\r\n")
        kind = {
            "bullet_list_open": "list",
            "ordered_list_open": "list",
            "blockquote_open": "quote",
            "fence": "code",
            "code_block": "code",
        }.get(token.type, token.type.removesuffix("_open"))
        text = raw
        if token.type == "heading_open":
            kind = token.tag
            text = tokens[i + 1].content
        blocks.append(Block(len(blocks) + 1, kind, start, start + len(raw), raw, text))
    frozen = tuple(blocks)
    return Draft(source, frozen, _outline(frozen))


def _repair(block: Block) -> Block:
    if block.kind != "paragraph":
        return block
    match = re.fullmatch(r" {0,3}(#{1,3})([^\r\n]+)", block.raw)
    if not match or not match[2][0].isalpha():
        return block
    level = len(match[1])
    if level == 1 and (block.id != 1 or len(match[2].split()) < 2):
        return block
    return replace(block, kind=f"h{level}", text=match[2].rstrip())


def parse_local(source: str) -> Draft:
    draft = parse(source)
    blocks = tuple(_repair(b) for b in draft.blocks)
    return Draft(source, blocks, _outline(blocks), "self_md_v2")


def title_candidate(doc: Draft) -> int | None:
    if doc.blocks:
        first = doc.blocks[0]
        if (
            first.kind == "paragraph"
            and re.fullmatch(r" {0,3}#[^#\s]+[ \t]*", first.raw)
            and first.raw.lstrip()[1].isalpha()
        ):
            return first.id
    return None


def with_title_hint(doc: Draft, hint: int | None) -> Draft:
    if hint is None or hint != title_candidate(doc):
        return doc
    first = doc.blocks[0]
    blocks = (replace(first, kind="h1", text=first.raw.strip()[1:]), *doc.blocks[1:])
    return replace(doc, blocks=blocks, outline=_outline(blocks))
