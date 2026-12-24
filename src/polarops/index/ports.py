"""What the indexer needs from an embedding model and a vector store."""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Protocol

Vector = list[float]
Record = tuple[str, Vector, dict[str, str]]  # id, vector, metadata


@dataclass(frozen=True)
class IndexInfo:
    dimension: int
    metric: str
    vector_type: str


class Embedder(Protocol):
    # Every attribute is part of the embedding profile: change one, get a new namespace.
    provider: str
    model: str
    revision: str
    version: str
    dimension: int
    normalization: str
    max_length: int

    def embed(self, texts: Sequence[str]) -> list[Vector]: ...


class VectorStore(Protocol):
    kind: str
    index_name: str

    def describe(self) -> IndexInfo | None:
        """None when the index does not exist. The indexer never creates one."""
        ...

    def upsert(self, namespace: str, records: Sequence[Record]) -> None: ...

    def fetch(self, namespace: str, ids: Sequence[str]) -> set[str]:
        """The ids among `ids` that are visible."""
        ...

    def list_ids(self, namespace: str) -> set[str]: ...

    def delete(self, namespace: str, ids: Sequence[str]) -> None: ...

    def query(
        self, namespace: str, vector: Vector, top_k: int, doc_ids: Sequence[str] | None = None
    ) -> list[tuple[str, float]]:
        """(id, cosine similarity), best first, optionally within some documents."""
        ...
