"""The interface ingestion needs from storage. `SqlStore` satisfies it."""

from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass, field
from datetime import datetime
from typing import Any, Protocol

from polarops.ingest.records import Prepared


class StoreError(Exception):
    """A batch could not be committed. Nothing from it was stored."""


@dataclass
class Counts:
    """Every row read lands in exactly one of the other buckets."""

    read: int = 0
    inserted: int = 0
    duplicate: int = 0
    conflict: int = 0
    updated: int = 0
    invalid: int = 0
    orphan: int = 0
    stale: int = 0
    rolled_back: int = 0

    def add(self, other: "Counts") -> None:
        for name, value in asdict(other).items():
            setattr(self, name, getattr(self, name) + value)

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


@dataclass(frozen=True)
class Stored:
    payload_hash: str
    source_updated_at: datetime | None = None
    # JSON of the stored row, kept with a conflict against it.
    payload: str = ""


@dataclass
class Snapshot:
    """What storage already holds for the keys in one batch."""

    existing: dict[str, Stored] = field(default_factory=dict)
    parents: dict[str, set[str]] = field(default_factory=dict)
    # (key, payload hash) of versions an operator replaced.
    replaced: set[tuple[str, str]] = field(default_factory=set)


@dataclass(frozen=True)
class Rejected:
    row: Prepared
    kind: str
    reason: str
    existing_key: str | None = None
    # The version the row clashed with.
    existing_payload: str | None = None
    existing_hash: str | None = None


@dataclass
class Plan:
    inserts: list[Prepared] = field(default_factory=list)
    updates: list[Prepared] = field(default_factory=list)
    rejected: list[Rejected] = field(default_factory=list)
    # Every row whose key is now stored: inserted, updated, duplicate or stale.
    settled: list[Prepared] = field(default_factory=list)
    counts: Counts = field(default_factory=Counts)


@dataclass(frozen=True)
class Quarantined:
    quarantine_id: int
    manifest_id: int
    feed: str
    source_system: str
    row_ref: int
    row_hash: str
    kind: str
    reason: str
    raw: dict[str, str]
    existing_key: str | None = None
    resolution: str | None = None
    previous_payload: str | None = None
    previous_hash: str | None = None


class Batch(Protocol):
    """One transaction. It commits when the context exits normally."""

    snapshot: Snapshot

    def apply(self, plan: Plan) -> None:
        """Write the plan and add its counts to the manifest, in the same transaction."""
        ...

    def replace(self, entry: Quarantined, row: Prepared) -> None:
        """Overwrite the stored row with a quarantined one, keeping the old version."""
        ...


class Store(Protocol):
    def begin_manifest(self, uri: str, content_hash: str, feed: str) -> int: ...

    def finish_manifest(self, manifest_id: int, status: str, counts: Counts) -> None: ...

    def manifest(self, manifest_id: int) -> dict[str, Any]:
        """Stored status and `rows_*` counts."""
        ...

    def batch(
        self,
        manifest_id: int,
        feed: str,
        source_system: str,
        keys: set[str],
        parent_keys: dict[str, set[str]],
    ) -> AbstractContextManager[Batch]: ...

    def quarantined(self) -> list[Quarantined]: ...

    def dismiss(self, quarantine_id: int) -> None: ...

    def records(self, feed: str) -> list[dict[str, Any]]:
        """Stored rows as JSON-compatible values."""
        ...

    def close(self) -> None: ...
