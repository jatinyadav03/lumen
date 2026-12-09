"""
Structure-aware chunking.

Retrieval quality depends heavily on chunk boundaries. Splitting every N characters cuts
sentences and mixes unrelated sections into one chunk, which hurts both keyword and vector
search. Instead:

1. Split into blocks (paragraphs, list items, code blocks), tracking the heading path
   ("Leave policy > Parental leave") and page number.
2. Pack consecutive blocks from the SAME section into chunks of ~target tokens.
3. Split oversized blocks at sentence boundaries.
4. Overlap: each chunk repeats the last ~overlap tokens of the previous chunk in the same
   section, so a fact that straddles a boundary is fully inside at least one chunk.

The heading path is stored with each chunk and indexed with extra weight for keyword
search; it is also shown to the model, which gives it context the text alone may lack.
"""

import re
from dataclasses import dataclass

from ..llm.base import estimate_tokens
from .parsers import Section

HEADING = re.compile(r"^(#{1,6})\s+(.+?)\s*#*\s*$")
SENTENCE_END = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])")


@dataclass
class Block:
    text: str
    heading: str | None
    page: int | None


@dataclass
class Chunk:
    content: str
    heading: str | None
    page: int | None
    token_count: int


def to_blocks(sections: list[Section], markdown: bool) -> list[Block]:
    blocks: list[Block] = []
    path: list[str] = []  # current heading stack, carried across pages/sections

    def flush(buf: list[str], page: int | None) -> None:
        text = "\n".join(buf).strip()
        buf.clear()
        if text:
            blocks.append(Block(text, " > ".join(path) or None, page))

    for section in sections:
        buf: list[str] = []
        in_code = False
        for line in section.text.replace("\r\n", "\n").split("\n"):
            if markdown and line.strip().startswith("```"):
                in_code = not in_code
                buf.append(line)
                if not in_code:
                    flush(buf, section.page)
                continue
            if in_code:
                buf.append(line)
                continue
            m = HEADING.match(line) if markdown else None
            if m:
                flush(buf, section.page)
                level = len(m.group(1))
                path[:] = path[: level - 1] + [m.group(2).strip()]
                continue
            if not line.strip():
                flush(buf, section.page)
                continue
            buf.append(line)
        flush(buf, section.page)
    return blocks


def _split_long(text: str, max_tokens: int) -> list[str]:
    if estimate_tokens(text) <= max_tokens:
        return [text]
    pieces: list[str] = []
    current = ""
    for sentence in SENTENCE_END.split(text):
        candidate = f"{current} {sentence}".strip()
        if current and estimate_tokens(candidate) > max_tokens:
            pieces.append(current)
            current = sentence
        else:
            current = candidate
    if current:
        pieces.append(current)
    # A single "sentence" can still be huge (tables, no punctuation): hard-wrap it.
    out: list[str] = []
    limit = max_tokens * 4
    for p in pieces:
        out.extend(p[i : i + limit] for i in range(0, len(p), limit)) if len(p) > limit else out.append(p)
    return out


def _tail(text: str, tokens: int) -> str:
    """The last ~`tokens` tokens of text, starting at a word boundary."""
    if tokens <= 0:
        return ""
    chars = tokens * 4
    if len(text) <= chars:
        return text
    tail = text[-chars:]
    space = tail.find(" ")
    return tail[space + 1 :] if space != -1 else tail


def chunk_sections(
    sections: list[Section], *, markdown: bool, target_tokens: int, overlap_tokens: int
) -> list[Chunk]:
    chunks: list[Chunk] = []
    parts: list[str] = []
    heading: str | None = None
    page: int | None = None

    def emit() -> None:
        nonlocal parts
        content = "\n\n".join(parts).strip()
        if content:
            chunks.append(Chunk(content, heading, page, estimate_tokens(content)))
        parts = []

    for block in to_blocks(sections, markdown):
        if parts and (block.heading != heading or block.page != page):
            emit()  # never mix sections or pages, so a citation points at one exact page
        if not parts:
            heading, page = block.heading, block.page
        # Leave room for the overlap carried into the next chunk.
        for piece in _split_long(block.text, max(50, target_tokens - overlap_tokens)):
            current = "\n\n".join(parts)
            if parts and estimate_tokens(current) + estimate_tokens(piece) > target_tokens:
                overlap = _tail(current, overlap_tokens)
                emit()
                heading, page = block.heading, block.page
                if overlap:
                    parts.append(overlap)
            parts.append(piece)
    emit()
    return chunks
