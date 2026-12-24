"""The local vector store: kept in memory and saved to `path`."""

import json
from collections.abc import Sequence
from pathlib import Path

from polarops.index.ports import IndexInfo, Record, Vector


class LocalStore:
    kind = "local"
    index_name = "local"

    def __init__(self, dimension: int, path: Path) -> None:
        self._info = IndexInfo(dimension, "cosine", "dense")
        self._path = path
        self._data: dict[str, dict[str, tuple[Vector, dict[str, str]]]] = {}

    def describe(self) -> IndexInfo:
        return self._info

    def upsert(self, namespace: str, records: Sequence[Record]) -> None:
        self._load()
        for key, vector, metadata in records:
            self._data.setdefault(namespace, {})[key] = (vector, metadata)
        self._save()

    def fetch(self, namespace: str, ids: Sequence[str]) -> set[str]:
        self._load()
        stored = self._data.get(namespace, {})
        return {key for key in ids if key in stored}

    def query(
        self, namespace: str, vector: Vector, top_k: int, doc_ids: Sequence[str] | None = None
    ) -> list[tuple[str, float]]:
        self._load()
        scored = [
            (key, sum(a * b for a, b in zip(vector, stored, strict=True)))
            for key, (stored, metadata) in self._data.get(namespace, {}).items()
            if doc_ids is None or metadata.get("doc_id") in doc_ids
        ]
        return sorted(scored, key=lambda hit: (-hit[1], hit[0]))[:top_k]

    def list_ids(self, namespace: str) -> set[str]:
        self._load()
        return set(self._data.get(namespace, {}))

    def delete(self, namespace: str, ids: Sequence[str]) -> None:
        self._load()
        for key in ids:
            self._data.get(namespace, {}).pop(key, None)
        self._save()

    def _load(self) -> None:
        # Re-read each time: another process may have written since.
        if self._path.exists():
            self._data = json.loads(self._path.read_text(encoding="utf-8"))

    def _save(self) -> None:
        temporary = self._path.with_suffix(".tmp")
        temporary.write_text(json.dumps(self._data), encoding="utf-8")
        temporary.replace(self._path)
