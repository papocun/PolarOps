"""The common representation every parser produces."""

from dataclasses import dataclass
from datetime import date, datetime

from pydantic import BaseModel, ConfigDict, Field

# Raise it when parsing changes, so unchanged files are indexed again.
PARSER_VERSION = "1"


@dataclass(frozen=True)
class Block:
    """A piece of text and where to find it, for citations."""

    text: str
    section: tuple[str, ...] = ()
    page: int | None = None
    sheet: str | None = None
    row: int | None = None
    end_row: int | None = None


class Metadata(BaseModel):
    """The optional `<file>.meta.json` beside a document."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    title: str = Field(default="", max_length=200)
    version: str = Field(default="", max_length=40)
    effective_from: date | None = None
    cargo_types: tuple[str, ...] = ()
    synthetic: bool = False


@dataclass(frozen=True)
class Document:
    doc_id: str
    source_path: str
    format: str
    content_hash: str
    title: str
    version: str
    effective_from: date | None
    cargo_types: tuple[str, ...]
    synthetic: bool
    blocks: tuple[Block, ...]
    ingested_at: datetime
    warnings: tuple[str, ...] = ()
    parser_version: str = PARSER_VERSION


class DocumentError(Exception):
    """One file could not be used. `kind` says why."""

    def __init__(self, kind: str, source_path: str, detail: str = "") -> None:
        super().__init__(f"{source_path}: {kind}{f' ({detail})' if detail else ''}")
        self.kind = kind
        self.source_path = source_path
        self.detail = detail
