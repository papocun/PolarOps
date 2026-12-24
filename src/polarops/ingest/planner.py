"""Decide what happens to each row. Pure: no storage, no clock."""

from polarops.ingest.records import FEEDS, Prepared
from polarops.ingest.store import Plan, Rejected, Snapshot, Stored


def plan_batch(feed_name: str, rows: list[Prepared], snapshot: Snapshot) -> Plan:
    feed = FEEDS[feed_name]
    plan = Plan()
    view = dict(snapshot.existing)
    for row in rows:
        plan.counts.read += 1
        if row.record is None:
            plan.counts.invalid += 1
            plan.rejected.append(Rejected(row, "invalid", row.error))
            continue
        missing = [
            f"unknown {parent} {key}"
            for parent, key in row.parent_keys
            if key not in snapshot.parents.get(parent, set())
        ]
        if missing:
            plan.counts.orphan += 1
            plan.rejected.append(Rejected(row, "orphan", missing[0]))
            continue
        current = view.get(row.key)
        updated_at = getattr(row.record, "source_updated_at", None) if feed.versioned else None
        stored = Stored(row.payload_hash, updated_at, row.record.model_dump_json())
        if current is None:
            plan.counts.inserted += 1
            plan.inserts.append(row)
            plan.settled.append(row)
            view[row.key] = stored
        elif current.payload_hash == row.payload_hash or (
            (row.key, row.payload_hash) in snapshot.replaced
        ):
            plan.counts.duplicate += 1
            plan.settled.append(row)
        elif updated_at and current.source_updated_at and updated_at != current.source_updated_at:
            if updated_at > current.source_updated_at:
                plan.counts.updated += 1
                plan.updates.append(row)
                plan.settled.append(row)
                view[row.key] = stored
            else:
                plan.counts.stale += 1
                plan.settled.append(row)
        else:
            plan.counts.conflict += 1
            plan.rejected.append(
                Rejected(
                    row,
                    "conflict",
                    "same key, different content",
                    row.key,
                    current.payload,
                    current.payload_hash,
                )
            )
    return plan
