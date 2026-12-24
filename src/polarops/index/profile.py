"""What makes two sets of vectors comparable. Indexing and retrieval must agree on it."""

import hashlib
import json

from polarops.index.chunking import CHUNKER_VERSION, ChunkSettings
from polarops.index.ports import Embedder, VectorStore

METRIC = "cosine"
VECTOR_TYPE = "dense"
# What is stored beside each vector. Raise it when that changes.
RECORD_SCHEMA = "1"


def profile(embedder: Embedder, store: VectorStore, chunks: ChunkSettings) -> tuple[str, str]:
    """(settings as JSON, namespace derived from them)."""
    settings = json.dumps(
        {
            "provider": embedder.provider,
            "model": embedder.model,
            "revision": embedder.revision,
            "embedding_version": embedder.version,
            "dimension": embedder.dimension,
            "vector_type": VECTOR_TYPE,
            "metric": METRIC,
            "normalization": embedder.normalization,
            "max_length": embedder.max_length,
            "chunk_size": chunks.size,
            "chunk_overlap": chunks.overlap,
            "chunker_version": CHUNKER_VERSION,
            "record_schema": RECORD_SCHEMA,
            "store": store.kind,
            "index_name": store.index_name,
        },
        sort_keys=True,
    )
    return settings, "p-" + hashlib.sha256(settings.encode()).hexdigest()[:24]
