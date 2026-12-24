"""Split parsed blocks into the pieces that are embedded. Sizes are in characters."""

import hashlib
import json
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass

from polarops.documents import Block, Document

# Raise it when splitting changes: it is part of the embedding profile.
CHUNKER_VERSION = "1"


@dataclass(frozen=True)
class ChunkSettings:
    size: int = 1200
    overlap: int = 150

    def __post_init__(self) -> None:
        if not 0 <= self.overlap < self.size:
            raise ValueError("overlap must be at least 0 and smaller than size")


@dataclass(frozen=True)
class Chunk:
    chunk_id: str
    text: str
    section: tuple[str, ...]
    page: int | None
    sheet: str | None
    row: int | None
    end_row: int | None

    @property
    def embedded_text(self) -> str:
        return embedded_text(self.section, self.text)


def embedded_text(section: Iterable[str], text: str) -> str:
    """Exactly what `chunk_id` hashes, so a stored vector can never be out of date."""
    path = " > ".join(section)
    return f"{path}\n{text}" if path else text


def _split(text: str, settings: ChunkSettings) -> Iterable[str]:
    start = 0
    while len(text) - start > settings.size:
        end = start + settings.size
        # Break between words when that still moves forward past the overlap.
        space = max(text.rfind(" ", start, end), text.rfind("\n", start, end))
        if space > start + settings.overlap:
            end = space
        yield text[start:end].strip()
        start = end - settings.overlap
        if settings.overlap:
            word = text.find(" ", start, end)
            start = word + 1 if word >= 0 else start
    yield text[start:].strip()


def chunk(document: Document, settings: ChunkSettings) -> list[Chunk]:
    return chunk_blocks(document.doc_id, document.blocks, settings)


def chunk_blocks(doc_id: str, blocks: Iterable[Block], settings: ChunkSettings) -> list[Chunk]:
    seen: Counter[tuple[tuple[str, ...], str]] = Counter()
    chunks: list[Chunk] = []
    for block in blocks:
        for text in _split(block.text, settings):
            if not text:
                continue
            occurrence = seen[block.section, text]
            seen[block.section, text] += 1
            identity = json.dumps([doc_id, block.section, text, occurrence], ensure_ascii=False)
            chunks.append(
                Chunk(
                    hashlib.sha256(identity.encode()).hexdigest(),
                    text,
                    block.section,
                    block.page,
                    block.sheet,
                    block.row,
                    block.end_row,
                )
            )
    return chunks
