"""Pinecone Starter and a local BGE-M3. Imports are lazy: tests need neither."""

import os
from collections.abc import Callable, Sequence
from typing import Any

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

from polarops.index.ports import IndexInfo, Record, Vector

UPSERT_BATCH = 50
BGE_M3 = "BAAI/bge-m3"
BGE_M3_REVISION = "5617a9f61b028005a4858fdac845db406aefb181"


class LiveSettings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env", env_ignore_empty=True, extra="ignore", hide_input_in_errors=True
    )

    live_calls_enabled: bool = False
    pinecone_api_key: SecretStr = SecretStr("")
    pinecone_index_name: str = "polarops"


class PineconeStore:
    """One existing serverless index. It is never created or deleted here."""

    kind = "pinecone"

    def __init__(self, client: Any, index_name: str) -> None:
        self._client = client
        self.index_name = index_name
        self._index: Any = None

    def _open(self) -> Any:
        if self._index is None:
            host = self._client.describe_index(self.index_name).host
            self._index = self._client.Index(host=host)
        return self._index

    def describe(self) -> IndexInfo | None:
        if not self._client.has_index(self.index_name):
            return None
        found = self._client.describe_index(self.index_name)
        return IndexInfo(found.dimension, found.metric, found.vector_type)

    def upsert(self, namespace: str, records: Sequence[Record]) -> None:
        # 100 vectors of 1024 numbers exceed Pinecone's 2 MB request limit.
        for start in range(0, len(records), UPSERT_BATCH):
            batch = list(records[start : start + UPSERT_BATCH])
            self._open().upsert(namespace=namespace, vectors=batch, show_progress=False)

    def fetch(self, namespace: str, ids: Sequence[str]) -> set[str]:
        if not ids:
            return set()
        return set(self._open().fetch(namespace=namespace, ids=list(ids)).vectors)

    def query(
        self, namespace: str, vector: Vector, top_k: int, doc_ids: Sequence[str] | None = None
    ) -> list[tuple[str, float]]:
        if doc_ids is not None and not doc_ids:
            return []
        within = None if doc_ids is None else {"doc_id": {"$in": list(doc_ids)}}
        found = self._open().query(namespace=namespace, vector=vector, top_k=top_k, filter=within)
        return [(match.id, float(match.score)) for match in found.matches]

    def list_ids(self, namespace: str) -> set[str]:
        pages = self._open().list(namespace=namespace)
        return {item.id for page in pages for item in page.vectors}

    def delete(self, namespace: str, ids: Sequence[str]) -> None:
        if ids:
            self._open().delete(namespace=namespace, ids=list(ids))


def pinecone_store(settings: LiveSettings) -> PineconeStore:
    if not settings.live_calls_enabled:
        raise RuntimeError("live calls are off: set LIVE_CALLS_ENABLED=true in .env")
    key = settings.pinecone_api_key.get_secret_value()
    if not key:
        raise RuntimeError("PINECONE_API_KEY is not set")
    from pinecone import Pinecone

    return PineconeStore(Pinecone(api_key=key), settings.pinecone_index_name)


def _load(name: str, revision: str) -> Any:
    # Otherwise transformers asks the Hub to convert the weights, on a thread that
    # keeps the process from exiting.
    os.environ.setdefault("DISABLE_SAFETENSORS_CONVERSION", "1")
    try:
        import torch
        from sentence_transformers import SentenceTransformer
    except ImportError:
        raise RuntimeError("BGE-M3 needs: uv sync --group embeddings") from None
    # Only the PyTorch files are fetched; the repository also holds a large ONNX copy.
    # Half the memory of float32: at full precision this machine pages instead of computing.
    options: dict[str, Any] = {
        "revision": revision,
        "device": "cpu",
        "model_kwargs": {"torch_dtype": torch.bfloat16},
    }
    try:
        return SentenceTransformer(name, local_files_only=True, **options)  # no network
    except OSError:
        return SentenceTransformer(name, **options)  # first run: download


class BgeM3Embedder:
    """Dense vectors from BGE-M3, computed on this machine."""

    provider = "local"
    model = BGE_M3
    revision = BGE_M3_REVISION
    version = "1-bfloat16"  # precision changes the vectors, so it is part of the profile
    dimension = 1024
    normalization = "l2"
    max_length = 8192

    def __init__(self, load: Callable[[str, str], Any] = _load) -> None:
        self._load = load
        self._model: Any = None

    def embed(self, texts: Sequence[str]) -> list[Vector]:
        if self._model is None:
            self._model = self._load(self.model, self.revision)
            self._model.max_seq_length = self.max_length
        vectors = self._model.encode(
            list(texts), batch_size=8, normalize_embeddings=True, show_progress_bar=False
        )
        return [vector.tolist() for vector in vectors]
