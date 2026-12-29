"""One function per format. Each returns blocks and warnings."""

import csv
import hashlib
import io
import os
import re
import shutil
import subprocess
import unicodedata
import zipfile
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import Any

import openpyxl
from openpyxl.utils import get_column_letter
from pydantic import ValidationError
from pypdf import PdfReader

from polarops.documents.model import Block, Document, DocumentError, Metadata

SIDECAR = ".meta.json"
MAX_BYTES = 20 * 1024 * 1024
MAX_UNPACKED_BYTES = 50 * 1024 * 1024  # an XLSX is a zip archive
MAX_SHEET_ROWS = 100_000
MAX_BLOCKS = 20_000
MAX_CHARS = 2_000_000  # of extracted text per document
MAX_CELL_CHARS = 2_000
MAX_COLUMNS = 256
MAX_PAGES = 500
MAX_SECONDS = 30  # checked between PDF pages
MAX_SIDECAR_BYTES = 64 * 1024
Parsed = tuple[list[Block], list[str]]

# No pattern here may backtrack over a long line.
_HEADING = re.compile(r"^ {0,3}(#{1,6})(?:[ \t]+|$)")
_UNDERLINE = re.compile(r"^ {0,3}(=+|-+)[ \t]*$")
_FENCE = re.compile(r"^ {0,3}(`{3,}|~{3,})(.*)$")
_NOT_A_PARAGRAPH = re.compile(r"^\s*([-*+>|]|\d+[.)])")


class _Refused(Exception):
    def __init__(self, kind: str) -> None:
        self.kind = kind


class _Budget:
    """Refuse as soon as the extracted text is too big, not after building it all."""

    def __init__(self) -> None:
        self.blocks = 0
        self.chars = 0

    def spend(self, text: str) -> str:
        self.blocks += 1
        self.chars += len(text)
        if self.blocks > MAX_BLOCKS or self.chars > MAX_CHARS:
            raise _Refused("too_large")
        return text


def _lines(data: bytes) -> list[str]:
    """Split on newlines only, so cited line numbers match an editor's."""
    lines = re.split(r"\r\n|\r|\n", data.decode("utf-8-sig"))
    return lines[:-1] if lines[-1] == "" else lines


def _title(rest: str) -> str:
    title = rest.strip()
    unclosed = title.rstrip("#")
    return unclosed.strip() if not unclosed or unclosed[-1] in " \t" else title


def _markdown(data: bytes) -> Parsed:
    blocks: list[Block] = []
    path: list[tuple[int, str]] = []
    pending: list[tuple[int, str]] = []
    fence = ""
    paragraph: int | None = None  # index in pending; None if not a paragraph
    other = False  # inside a list, quote or table until the next blank line
    bare = False  # the last heading has nothing under it yet

    def close() -> None:
        nonlocal bare, paragraph, other
        filled = [index for index, (_, line) in enumerate(pending) if line.strip()]
        if filled:
            kept = pending[filled[0] : filled[-1] + 1]
            section = tuple(title for _, title in path)
            text = "\n".join(line for _, line in kept).strip()
            blocks.append(Block(text, section, row=kept[0][0], end_row=kept[-1][0]))
            bare = False
        pending.clear()
        paragraph, other = None, False

    def keep_bare(level: int) -> None:
        # A heading with no body and no sub-heading would otherwise lose its words.
        if bare and level <= path[-1][0] and path[-1][1]:
            section = tuple(title for _, title in path)
            blocks.append(Block(path[-1][1], section))

    def heading(level: int, title: str) -> None:
        nonlocal path, bare
        keep_bare(level)
        bare = True
        path = [item for item in path if item[0] < level]
        path.append((level, title))

    for number, line in enumerate(_lines(data), 1):
        marker = _FENCE.match(line)
        if fence:
            closes = marker and marker.group(1).startswith(fence) and not marker.group(2).strip()
            fence = "" if closes else fence
            pending.append((number, line))
            paragraph, other = None, False
            continue
        if marker and not (marker.group(1)[0] == "`" and "`" in marker.group(2)):
            fence = marker.group(1)
            pending.append((number, line))
            paragraph, other = None, False
            continue
        atx = _HEADING.match(line)
        underline = _UNDERLINE.match(line)
        if atx:
            close()
            heading(len(atx.group(1)), _title(line[atx.end() :]))
            continue
        if underline and paragraph is not None:
            title = " ".join(text.strip() for _, text in pending[paragraph:])
            del pending[paragraph:]
            close()
            heading(1 if underline.group(1)[0] == "=" else 2, title)
            continue
        if not line.strip():
            paragraph, other = None, False
        elif paragraph is None and not other:
            if _NOT_A_PARAGRAPH.match(line):
                other = True
            else:
                paragraph = len(pending)
        pending.append((number, line))
    close()
    keep_bare(0)
    return blocks, []


def _text(data: bytes) -> Parsed:
    blocks: list[Block] = []
    lines: list[str] = []
    start = 0
    for number, line in enumerate([*_lines(data), ""], 1):
        if line.strip():
            start = start or number
            lines.append(line.rstrip())
        elif lines:
            blocks.append(Block("\n".join(lines), row=start, end_row=number - 1))
            lines, start = [], 0
    return blocks, []


def _fields(header: list[str], values: list[str]) -> str:
    names = header + [f"column {n}" for n in range(len(header) + 1, len(values) + 1)]
    if any(len(value) > MAX_CELL_CHARS for value in [*header, *values]):
        raise _Refused("too_large")
    return "; ".join(
        f"{name}: {value}" for name, value in zip(names, values, strict=False) if value
    )


def _csv(data: bytes) -> Parsed:
    reader = csv.reader(io.StringIO(data.decode("utf-8-sig"), newline=""), strict=True)
    header: list[str] = []
    blocks: list[Block] = []
    previous = 0
    budget = _Budget()
    for values in reader:
        first, previous = previous + 1, reader.line_num
        cells = [v.strip() for v in values]
        if not header:
            header = cells if any(cells) else []
        elif text := _fields(header, cells):
            end = previous if previous > first else None
            blocks.append(Block(budget.spend(text), row=first, end_row=end))
    return blocks, []


def _merged(data: bytes) -> list[str]:
    """openpyxl's streaming reader does not report merged ranges, so look in the archive."""
    with zipfile.ZipFile(io.BytesIO(data)) as archive:
        if sum(item.file_size for item in archive.infolist()) > MAX_UNPACKED_BYTES:
            raise _Refused("too_large")
        return [
            f"{name}: merged cells; a value appears only in the first cell"
            for name in archive.namelist()
            if name.startswith("xl/worksheets/") and b"<mergeCell " in archive.read(name)
        ]


def _sheet(sheet: Any, formulas: Any, budget: _Budget, warnings: list[str]) -> list[Block]:
    # The declared size can be wrong in both directions; read what is there.
    sheet.reset_dimensions()
    formulas.reset_dimensions()
    header: list[str] = []
    above: list[tuple[int, list[str]]] = []  # single-cell rows before the header
    blocks: list[Block] = []

    def add(number: int, text: str) -> None:
        if text:
            blocks.append(Block(budget.spend(text), sheet=sheet.title, row=number))

    pairs = zip(sheet.iter_rows(), formulas.iter_rows(), strict=False)
    for number, (row, source) in enumerate(pairs, 1):
        if number > MAX_SHEET_ROWS or len(row) > MAX_COLUMNS:
            raise _Refused("too_large")
        cells = ["" if c.value is None else str(c.value).strip() for c in row]
        for column, (cell, original) in enumerate(zip(cells, source, strict=False)):
            if not cell and original.data_type == "f":
                letter = get_column_letter(column + 1)
                warnings.append(f"{sheet.title}!{letter}{number}: formula has no stored value")
        filled = sum(1 for cell in cells if cell)
        if header:
            add(number, _fields(header, cells))
        elif filled > 1:
            header = cells
            for earlier, values in above:
                add(earlier, " ".join(filter(None, values)))
        elif filled:
            above.append((number, cells))
            if len(above) > 3:  # too far down to be a banner: a one-column table
                header = above[0][1]
                for earlier, values in above[1:]:
                    add(earlier, _fields(header, values))
    if not header and above:  # a one-column sheet
        header = above[0][1]
        for earlier, values in above[1:]:
            add(earlier, _fields(header, values))
    return blocks


def _xlsx(data: bytes) -> Parsed:
    warnings = _merged(data)
    values = openpyxl.load_workbook(io.BytesIO(data), data_only=True, read_only=True)
    formulas = openpyxl.load_workbook(io.BytesIO(data), data_only=False, read_only=True)
    blocks: list[Block] = []
    budget = _Budget()
    for sheet in values.worksheets:
        if sheet.sheet_state != "visible":
            warnings.append(f"{sheet.title}: hidden sheet skipped")
            continue
        blocks += _sheet(sheet, formulas[sheet.title], budget, warnings)
    return blocks, warnings


def _ocr_page(data: bytes, number: int, deadline: float) -> str:
    renderer = shutil.which("pdftoppm")
    recognizer = shutil.which("tesseract")
    if not renderer or not recognizer:
        raise _Refused("ocr_unavailable")
    try:
        with TemporaryDirectory() as directory:
            prefix = str(Path(directory) / "page")
            subprocess.run(
                [renderer, "-f", str(number), "-l", str(number), "-singlefile",
                 "-scale-to", "2400", "-gray", "-", prefix],
                input=data, capture_output=True, check=True, timeout=max(0, deadline - monotonic()),
            )
            result = subprocess.run(
                [recognizer, prefix + ".pgm", "stdout"],
                capture_output=True, check=True, timeout=max(0, deadline - monotonic()),
            )
            return result.stdout.decode("utf-8").strip()
    except subprocess.TimeoutExpired:
        raise _Refused("too_large") from None
    except (OSError, subprocess.CalledProcessError, UnicodeError):
        raise _Refused("ocr_failed") from None


def _pdf(data: bytes) -> Parsed:
    reader = PdfReader(io.BytesIO(data))
    if reader.is_encrypted:
        raise _Refused("encrypted")
    blocks: list[Block] = []
    warnings: list[str] = []
    if len(reader.pages) > MAX_PAGES:
        raise _Refused("too_large")
    budget = _Budget()
    deadline = monotonic() + MAX_SECONDS
    for number, page in enumerate(reader.pages, 1):
        if monotonic() >= deadline:
            raise _Refused("too_large")
        text = (page.extract_text() or "").strip()
        if not text:
            try:
                text = _ocr_page(data, number, deadline)
            except _Refused as error:
                if error.kind == "too_large":
                    raise
                warnings.append(f"page {number}: {error.kind}")
                continue
            if text:
                warnings.append(f"page {number}: text recognized by OCR")
        if text:
            blocks.append(Block(budget.spend(text), page=number))
        else:
            warnings.append(f"page {number}: no extractable text")
    if not blocks and warnings:
        for kind in ("ocr_unavailable", "ocr_failed"):
            if any(warning.endswith(kind) for warning in warnings):
                raise _Refused(kind)
        raise _Refused("no_text")
    return blocks, warnings


PARSERS: dict[str, Callable[[bytes], Parsed]] = {
    ".md": _markdown,
    ".txt": _text,
    ".csv": _csv,
    ".xlsx": _xlsx,
    ".pdf": _pdf,
}


def parse(path: Path, root: Path) -> Document:
    """`root` is the document folder; identity comes from the path below it."""
    if not path.is_relative_to(root) or ".." in path.relative_to(root).parts:
        raise DocumentError("outside_root", path.name)
    relative = _relative(path, root)
    parser = PARSERS.get(path.suffix.lower())
    if parser is None:
        raise DocumentError("unsupported", relative)
    try:
        if path.stat().st_size > MAX_BYTES:
            raise DocumentError("too_large", relative)
        data = path.read_bytes()
        sidecar_path = path.with_name(path.name + SIDECAR)
        sidecar = b""
        if sidecar_path.exists():
            if sidecar_path.stat().st_size > MAX_SIDECAR_BYTES:
                raise DocumentError("metadata", relative, "sidecar too large")
            sidecar = sidecar_path.read_bytes()
        described = sidecar.removeprefix(b"\xef\xbb\xbf")
    except OSError as error:
        raise DocumentError("unreadable", relative, type(error).__name__) from None
    if not data.strip():
        raise DocumentError("empty", relative)
    try:
        metadata = Metadata.model_validate_json(described) if sidecar else Metadata()
    except ValidationError:
        raise DocumentError("metadata", relative, "invalid sidecar") from None
    try:
        blocks, warnings = parser(data)
    except _Refused as refused:
        raise DocumentError(refused.kind, relative) from None
    except Exception as error:  # parser libraries raise many unrelated types
        raise DocumentError("corrupt", relative, type(error).__name__) from None
    if not blocks:
        raise DocumentError("empty", relative)
    if len(blocks) > MAX_BLOCKS:
        raise DocumentError("too_large", relative)
    return Document(
        doc_id=relative.lower(),
        source_path=relative,
        format=path.suffix.lower()[1:],
        # The sidecar decides versioning and filtering, so editing it is a change too.
        content_hash=hashlib.sha256(len(data).to_bytes(8, "big") + data + sidecar).hexdigest(),
        title=metadata.title or path.stem,
        version=metadata.version,
        effective_from=metadata.effective_from,
        cargo_types=metadata.cargo_types,
        synthetic=metadata.synthetic,
        blocks=tuple(blocks),
        ingested_at=datetime.now(UTC),
        warnings=tuple(warnings),
    )


def _relative(path: Path, root: Path) -> str:
    return unicodedata.normalize("NFC", path.relative_to(root).as_posix())


def _files(folder: Path) -> tuple[list[Path], list[tuple[str, Path]]]:
    """Files, and what was skipped. Links and junctions are never followed."""
    files: list[Path] = []
    skipped: list[tuple[str, Path]] = []
    try:
        with os.scandir(folder) as entries:
            found = list(entries)
    except OSError:
        return files, [("unreadable", folder)]
    for entry in found:
        path = Path(entry.path)
        if entry.is_symlink() or entry.is_junction():
            skipped.append(("link", path))
        elif entry.is_dir():
            below, missed = _files(path)
            files += below
            skipped += missed
        elif not entry.name.endswith(SIDECAR):
            files.append(path)
    return files, skipped


def parse_folder(root: Path) -> tuple[list[Document], list[DocumentError]]:
    # An empty result for a mistyped folder would look like every document was deleted.
    if not root.is_dir():
        raise DocumentError("no_folder", root.name)
    files, skipped = _files(root)
    errors = [DocumentError(kind, _relative(path, root)) for kind, path in skipped]
    by_id: dict[str, list[Path]] = {}
    for path in files:
        by_id.setdefault(_relative(path, root).lower(), []).append(path)
    documents: list[Document] = []
    for _, paths in sorted(by_id.items()):
        if len(paths) > 1:
            errors += [DocumentError("duplicate_id", _relative(p, root)) for p in paths]
            continue
        try:
            documents.append(parse(paths[0], root))
        except DocumentError as error:
            errors.append(error)
    return documents, errors
