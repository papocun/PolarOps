"""Source adapters. A new format is a new class with the same `Source` attributes."""

import csv
import hashlib
import io
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

Row = dict[str, str]


class Source(Protocol):
    @property
    def feed(self) -> str: ...

    @property
    def source_system(self) -> str: ...

    @property
    def uri(self) -> str: ...

    def read(self) -> tuple[str, list[tuple[int, Row]]]:
        """Return the content hash and the rows with their line numbers."""
        ...


@dataclass(frozen=True)
class CsvSource:
    path: Path
    feed: str
    source_system: str

    @property
    def uri(self) -> str:
        return self.path.resolve().as_posix()

    def read(self) -> tuple[str, list[tuple[int, Row]]]:
        try:
            content = self.path.read_bytes()
            reader = csv.DictReader(io.StringIO(content.decode("utf-8-sig"), newline=""))
            rows = [(reader.line_num, _clean(row)) for row in reader]
        except (OSError, UnicodeDecodeError, csv.Error) as error:
            raise ValueError(f"cannot read {self.path.name}: {error}") from error
        return hashlib.sha256(content).hexdigest(), rows


def _clean(row: dict[str | None, str | list[str] | None]) -> Row:
    # DictReader uses a None key for surplus cells and a None value for missing ones.
    return {
        "(surplus cells)" if key is None else key: (
            ",".join(value) if isinstance(value, list) else value or ""
        )
        for key, value in row.items()
    }
