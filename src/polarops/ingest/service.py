"""Load one source in batches, or resolve one quarantined conflict."""

import logging
from dataclasses import dataclass

from pydantic import TypeAdapter, ValidationError

from polarops.domain import Identifier
from polarops.ingest.planner import plan_batch
from polarops.ingest.records import Prepared, prepare
from polarops.ingest.sources import Source
from polarops.ingest.store import Counts, Store, StoreError

log = logging.getLogger(__name__)
BATCH_SIZE = 500


@dataclass(frozen=True)
class IngestReport:
    manifest_id: int
    status: str  # complete, partial or failed
    counts: Counts
    error: str = ""


def ingest(source: Source, store: Store, batch_size: int = BATCH_SIZE) -> IngestReport:
    """Stops at the first batch that cannot commit. Rerunning the same source converges."""
    try:
        TypeAdapter(Identifier).validate_python(source.source_system)
    except ValidationError as error:
        raise ValueError(f"bad source system name: {source.source_system[:80]!r}") from error
    # Keeps every IN list well under SQL Server's 2100 parameter limit.
    batch_size = max(1, min(batch_size, 1000))
    content_hash, raw_rows = source.read()
    rows = [prepare(source.feed, source.source_system, line, raw) for line, raw in raw_rows]
    manifest_id = store.begin_manifest(source.uri, content_hash, source.feed)
    total, status, message = Counts(), "complete", ""
    for start in range(0, len(rows), batch_size):
        chunk = rows[start : start + batch_size]
        try:
            with store.batch(
                manifest_id, source.feed, source.source_system, *_wanted(chunk)
            ) as batch:
                plan = plan_batch(source.feed, chunk, batch.snapshot)
                batch.apply(plan)
        except StoreError as error:
            status = "partial" if start else "failed"
            message = str(error)
            total.add(Counts(read=len(rows) - start, rolled_back=len(rows) - start))
            log.error("manifest %s stopped at row %s: %s", manifest_id, start, error)
            break
        total.add(plan.counts)
    try:
        store.finish_manifest(manifest_id, status, total)
    except StoreError as error:
        # The next run of this source closes the manifest from its committed counts.
        status, message = "partial" if total.read > total.rolled_back else "failed", str(error)
        log.error("manifest %s could not be closed: %s", manifest_id, error)
    return IngestReport(manifest_id, status, total, message)


def resolve(store: Store, quarantine_id: int, decision: str) -> None:
    """Operator action on a quarantined row: `dismiss` it, or `replace` the stored row with it."""
    entry = next((q for q in store.quarantined() if q.quarantine_id == quarantine_id), None)
    if entry is None:
        raise ValueError(f"no quarantine entry {quarantine_id}")
    if entry.resolution:
        raise ValueError(f"entry {quarantine_id} is already resolved: {entry.resolution}")
    if decision == "dismiss":
        store.dismiss(quarantine_id)
        return
    if decision != "replace" or entry.kind != "conflict":
        raise ValueError(f"cannot {decision} a {entry.kind} entry")
    row = prepare(entry.feed, entry.source_system, entry.row_ref, entry.raw)
    with store.batch(entry.manifest_id, entry.feed, entry.source_system, *_wanted([row])) as batch:
        batch.replace(entry, row)


def _wanted(rows: list[Prepared]) -> tuple[set[str], dict[str, set[str]]]:
    parents: dict[str, set[str]] = {}
    for row in rows:
        for parent, key in row.parent_keys:
            parents.setdefault(parent, set()).add(key)
    return {row.key for row in rows if row.record is not None}, parents
