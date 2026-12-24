"""SQL decides which text applies; the vector store only ranks it.

A failure is reported as `unavailable`, never as "no policy".
"""

import json
import re
from dataclasses import dataclass
from datetime import date
from typing import Any

from sqlalchemy import Engine, text

from polarops.index.chunking import ChunkSettings
from polarops.index.ports import Embedder, VectorStore
from polarops.index.profile import profile

MAX_CANDIDATES = 200
# Passages this close to the best one count as equally good when judging ambiguity.
# A judgement, not a measurement.
AMBIGUITY_MARGIN = 0.05
# The evidence threshold, per embedding model, measured on development questions.
MEASURED_MIN_SCORE = {"BAAI/bge-m3": 0.573}
# Whole words: "defrost" and "pre-chill" say nothing about which cargo is meant.
_CARGO_WORDS = {
    "CT-CHILLED": re.compile(r"(?<!pre-)\bchill(ed|er)?\b|\bCT-CHILLED\b", re.I),
    "CT-FROZEN": re.compile(r"\bfroz(e|en)\b|\bCT-FROZEN\b", re.I),
}


@dataclass(frozen=True)
class Passage:
    chunk_id: str
    text: str
    score: float
    doc_id: str
    version_id: int
    title: str
    declared_version: str
    effective_from: date
    synthetic: bool
    section: tuple[str, ...]
    page: int | None
    sheet: str | None
    row_from: int | None
    row_to: int | None

    @property
    def citation(self) -> str:
        name = f"{self.title} v{self.declared_version}" if self.declared_version else self.title
        parts = [name]
        if self.section:
            parts.append(f"section {' > '.join(self.section)}")
        if self.page:
            parts.append(f"page {self.page}")
        if self.sheet:
            parts.append(f"sheet {self.sheet}")
        if self.row_from:
            unit = "row" if self.sheet or self.doc_id.endswith(".csv") else "line"
            many = self.row_to and self.row_to != self.row_from
            parts.append(
                f"{unit}s {self.row_from}-{self.row_to}" if many else f"{unit} {self.row_from}"
            )
        return ", ".join(parts)


@dataclass(frozen=True)
class Evidence:
    status: str  # ok, ambiguous, insufficient_evidence or unavailable
    passages: tuple[Passage, ...] = ()
    detail: str = ""


def _named_cargo(value: str) -> set[str]:
    return {cargo for cargo, pattern in _CARGO_WORDS.items() if pattern.search(value)}


class Retriever:
    @property
    def store(self) -> VectorStore:
        return self._store

    @property
    def embedder(self) -> Embedder:
        return self._embedder

    def __init__(
        self,
        engine: Engine,
        store: VectorStore,
        embedder: Embedder,
        *,
        min_score: float | None = None,
        chunks: ChunkSettings | None = None,
    ) -> None:
        """`engine` is the reader login. `min_score` defaults to the measured one."""
        self._engine = engine
        self._store = store
        self._embedder = embedder
        if min_score is None:
            if embedder.model not in MEASURED_MIN_SCORE:
                raise ValueError(f"no measured threshold for {embedder.model}; give one")
            min_score = MEASURED_MIN_SCORE[embedder.model]
        self.min_score = min_score
        _, self.namespace = profile(embedder, store, chunks or ChunkSettings())

    def retrieve(
        self, query: str, as_of: date, *, cargo_type: str | None = None, k: int = 5
    ) -> Evidence:
        if cargo_type and cargo_type not in _CARGO_WORDS:
            raise ValueError(f"unknown cargo type; use one of {', '.join(_CARGO_WORDS)}")
        try:
            rows = self._rows()
            if not rows:
                return Evidence("unavailable", detail="nothing is indexed")
            if rows[0]["namespace"] != self.namespace:
                return Evidence("unavailable", detail="the index was built with another profile")
            allowed = self._applicable(rows, as_of, cargo_type)
            hits = self._search(query, allowed, k)
        except Exception as error:  # SQL, store and model libraries raise their own types
            # Only the type: a message could carry a key or document text.
            return Evidence("unavailable", detail=type(error).__name__)
        # The search has no score cut, so too few results means vectors are missing.
        if len(hits) < min(k, len(allowed)):
            return Evidence("unavailable", detail="the vector index is incomplete")
        candidates = [self._passage(allowed[key], score) for key, score in hits[:k]]
        passages = [p for p in candidates if p.score >= self.min_score]
        if not passages:
            return Evidence("insufficient_evidence")
        others = self._competing(query, cargo_type, candidates)
        if not others:
            return Evidence("ok", tuple(passages))
        # The other cargo's rule is shown even when it scored just under the cut.
        passages += [p for p in others if p not in passages]
        return Evidence("ambiguous", tuple(sorted(passages, key=lambda p: -p.score)))

    def _rows(self) -> list[dict[str, Any]]:
        with self._engine.connect() as connection:
            result = connection.execute(text("SELECT * FROM semantic.v_policy_chunks"))
            return [dict(row) for row in result.mappings()]

    @staticmethod
    def _applicable(
        rows: list[dict[str, Any]], as_of: date, cargo_type: str | None
    ) -> dict[str, dict[str, Any]]:
        # The version in force is chosen first and filtered second: the other way round,
        # a filter could bring back a version that has been superseded.
        newest: dict[str, tuple[date, int]] = {}
        for row in rows:
            if row["effective_from"] <= as_of:
                found = (row["effective_from"], row["version_id"])
                newest[row["doc_id"]] = max(newest.get(row["doc_id"], found), found)
        chosen = {version for _, version in newest.values()}
        allowed: dict[str, dict[str, Any]] = {}
        for row in sorted(rows, key=lambda r: (r["version_id"], r["position"])):
            if row["version_id"] not in chosen:
                continue
            if cargo_type:
                cargo = json.loads(row["cargo_types"])  # none listed means it applies to all
                # A policy may cover both cargos while this passage is about the other one.
                named = _named_cargo(" ".join([*json.loads(row["section"]), row["text"]]))
                if (cargo and cargo_type not in cargo) or (named and cargo_type not in named):
                    continue
            allowed.setdefault(row["chunk_id"], row)
        return allowed

    def _search(
        self, query: str, allowed: dict[str, dict[str, Any]], k: int
    ) -> list[tuple[str, float]]:
        if not allowed:
            return []
        vector = self._embedder.embed([query])[0]
        documents = sorted({row["doc_id"] for row in allowed.values()})
        wanted = 2 * k
        while True:
            hits = self._store.query(self.namespace, vector, wanted, documents)
            live = [hit for hit in hits if hit[0] in allowed]
            # The store may still hold vectors SQL no longer serves, so ask for more.
            if len(live) >= k or len(hits) < wanted or wanted >= MAX_CANDIDATES:
                return live
            wanted = min(2 * wanted, MAX_CANDIDATES)

    @staticmethod
    def _passage(row: dict[str, Any], score: float) -> Passage:
        return Passage(
            chunk_id=row["chunk_id"],
            text=row["text"],
            score=score,
            doc_id=row["doc_id"],
            version_id=row["version_id"],
            title=row["title"],
            declared_version=row["declared_version"],
            effective_from=row["effective_from"],
            synthetic=bool(row["synthetic"]),
            section=tuple(json.loads(row["section"])),
            page=row["page"],
            sheet=row["sheet"],
            row_from=row["row_from"],
            row_to=row["row_to"],
        )

    @staticmethod
    def _competing(query: str, cargo_type: str | None, candidates: list[Passage]) -> list[Passage]:
        """No cargo type was named, and near-best passages are about different ones."""
        if cargo_type or _named_cargo(query):
            return []
        best = candidates[0].score
        specific: list[Passage] = []
        named: set[str] = set()
        for passage in candidates:
            found = _named_cargo(" ".join([*passage.section, passage.text]))
            if passage.score >= best - AMBIGUITY_MARGIN and len(found) == 1:
                specific.append(passage)
                named |= found
        return specific if len(named) > 1 else []
