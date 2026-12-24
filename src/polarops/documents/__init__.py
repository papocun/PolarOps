"""Turn policy files into one representation with provenance. No OCR."""

from polarops.documents.model import Block, Document, DocumentError
from polarops.documents.parsers import parse, parse_folder

__all__ = ["Block", "Document", "DocumentError", "parse", "parse_folder"]
