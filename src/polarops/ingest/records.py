"""What each feed contains: its contract, its key, its parents and its hashes."""

import hashlib
import json
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from polarops.domain import (
    CargoType,
    HistoricalObservation,
    Shipment,
    TelemetryEvent,
    Vehicle,
    iso,
)
from polarops.ingest.sources import Row


@dataclass(frozen=True)
class Feed:
    model: type[BaseModel]
    key: Callable[[Any], str]
    # (parent feed, field holding the parent's key)
    parents: tuple[tuple[str, str], ...] = ()
    # Reference feeds are versioned by source_updated_at; event feeds never change.
    versioned: bool = False


def _event_key(event: TelemetryEvent) -> str:
    return event.source_event_id or f"{event.shipment_id}|{event.sensor_id}|{iso(event.event_ts)}"


FEEDS: dict[str, Feed] = {
    "vehicles": Feed(Vehicle, lambda r: r.vehicle_id, versioned=True),
    "cargo_types": Feed(CargoType, lambda r: r.cargo_type_id, versioned=True),
    "shipments": Feed(
        Shipment,
        lambda r: r.shipment_id,
        parents=(("vehicles", "vehicle_id"), ("cargo_types", "cargo_type_id")),
        versioned=True,
    ),
    "telemetry": Feed(TelemetryEvent, _event_key, parents=(("shipments", "shipment_id"),)),
    "observations": Feed(HistoricalObservation, lambda r: iso(r.event_ts)),
}


def digest(value: dict[str, Any]) -> str:
    text = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def payload_hash(record: BaseModel) -> str:
    return digest(record.model_dump(mode="json", exclude={"data_origin"}))


@dataclass(frozen=True)
class Prepared:
    """A source row after its contract has been applied."""

    row_ref: int
    raw: Row
    row_hash: str
    record: BaseModel | None = None
    key: str = ""
    payload_hash: str = ""
    error: str = ""
    parent_keys: tuple[tuple[str, str], ...] = field(default=())


def prepare(feed_name: str, source_system: str, row_ref: int, raw: Row) -> Prepared:
    feed = FEEDS[feed_name]
    row_hash = digest(dict(raw))
    try:
        record = feed.model.model_validate(raw)
    except ValidationError as error:
        first = error.errors()[0]
        reason = f"{'.'.join(map(str, first['loc']))}: {first['msg']}"
        # 100 characters always fit nvarchar(200), even outside the BMP.
        return Prepared(row_ref, raw, row_hash, error=reason[:100])
    if getattr(record, "source_system", source_system) != source_system:
        return Prepared(row_ref, raw, row_hash, error="source_system: differs from the adapter")
    return Prepared(
        row_ref,
        raw,
        row_hash,
        record=record,
        key=feed.key(record),
        payload_hash=payload_hash(record),
        parent_keys=tuple((parent, getattr(record, name)) for parent, name in feed.parents),
    )
