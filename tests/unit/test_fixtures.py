"""Synthetic feeds. Expected outcomes are written by hand, not derived from the generator."""

import csv
import hashlib
from datetime import UTC, datetime
from pathlib import Path

import pytest
from pydantic import BaseModel, ValidationError

from polarops.domain import (
    CargoType,
    HistoricalObservation,
    Shipment,
    ShipmentStatus,
    TelemetryEvent,
    Vehicle,
)
from polarops.fixtures import generate

pytestmark = pytest.mark.unit

BASE = datetime(2026, 1, 15, tzinfo=UTC)
COMMITTED = Path(__file__).parents[2] / "data" / "fixtures"
CONTRACTS: dict[str, type[BaseModel]] = {
    "vehicles": Vehicle,
    "cargo_types": CargoType,
    "shipments": Shipment,
    "telemetry": TelemetryEvent,
    "observations": HistoricalObservation,
}
Row = dict[str, str]


@pytest.fixture(scope="module")
def feeds(tmp_path_factory: pytest.TempPathFactory) -> Path:
    out = tmp_path_factory.mktemp("feeds")
    generate(out, seed=42, base_time=BASE)
    return out


def rows(root: Path, batch: str, feed: str) -> list[Row]:
    with (root / batch / f"{feed}.csv").open(encoding="utf-8", newline="") as handle:
        return list(csv.DictReader(handle))


def at(hour: int) -> str:
    return f"2026-01-15T{hour:02d}:00:00Z"


def events(batch: list[Row], shipment: str, hour: str) -> list[Row]:
    return [r for r in batch if r["shipment_id"] == shipment and r["event_ts"] == hour]


def shipment(batch: list[Row], shipment_id: str) -> Row:
    (row,) = [r for r in batch if r["shipment_id"] == shipment_id]
    return row


def digest(root: Path) -> dict[str, str]:
    return {
        path.relative_to(root).as_posix(): hashlib.sha256(path.read_bytes()).hexdigest()
        for path in sorted(root.rglob("*.csv"))
    }


def test_only_the_three_planted_rows_violate_their_contract(feeds: Path) -> None:
    rejected: list[tuple[str, str]] = []
    for path in sorted(feeds.rglob("*.csv")):
        for row in rows(feeds, path.parent.name, path.stem):
            try:
                CONTRACTS[path.stem].model_validate(row)
            except ValidationError as error:
                rejected.append((path.parent.name, str(error.errors()[0]["loc"][0])))

    assert sorted(rejected) == [
        ("initial", "latitude"),
        ("initial", "shipment_id"),
        ("initial", "temperature_c"),
    ]


def test_every_row_is_labelled_synthetic(feeds: Path) -> None:
    origins = {
        row["data_origin"]
        for path in feeds.rglob("*.csv")
        for row in rows(feeds, path.parent.name, path.stem)
    }

    assert origins == {"synthetic"}


def test_initial_shipments_cover_every_status(feeds: Path) -> None:
    statuses = {row["status"] for row in rows(feeds, "initial", "shipments")}

    assert statuses == {status.value for status in ShipmentStatus}


def test_temperature_breach(feeds: Path) -> None:
    telemetry = rows(feeds, "initial", "telemetry")

    (breach,) = events(telemetry, "SHP-0002", at(4))
    assert float(breach["temperature_c"]) > 30


def test_late_shipment_has_a_later_current_eta(feeds: Path) -> None:
    late = shipment(rows(feeds, "initial", "shipments"), "SHP-0003")

    assert (late["status"], late["planned_eta"], late["current_eta"]) == (
        "delayed",
        at(12),
        at(21),
    )


def test_two_sensors_share_one_timestamp(feeds: Path) -> None:
    pair = events(rows(feeds, "initial", "telemetry"), "SHP-0001", at(2))

    assert sorted(row["sensor_id"] for row in pair) == ["probe-a", "probe-b"]


def test_orphan_event_shipment_arrives_only_in_updates(feeds: Path) -> None:
    assert events(rows(feeds, "initial", "telemetry"), "SHP-0007", at(1))
    assert "SHP-0007" not in {r["shipment_id"] for r in rows(feeds, "initial", "shipments")}
    assert shipment(rows(feeds, "updates", "shipments"), "SHP-0007")


def test_appended_batch_holds_new_events_and_one_older_than_all_initial(feeds: Path) -> None:
    hours = sorted(row["event_ts"] for row in rows(feeds, "appended", "telemetry"))

    assert hours == ["2026-01-14T23:00:00Z", at(6), at(7)]


def test_updates_replay_one_event_and_change_another(feeds: Path) -> None:
    initial = rows(feeds, "initial", "telemetry")
    updates = rows(feeds, "updates", "telemetry")

    assert events(updates, "SHP-0001", at(0)) == events(initial, "SHP-0001", at(0))
    (before,) = events(initial, "SHP-0001", at(1))
    (after,) = events(updates, "SHP-0001", at(1))
    assert {key for key in before if before[key] != after[key]} == {"temperature_c"}


def test_shipment_updates_are_newer_older_and_conflicting(feeds: Path) -> None:
    initial = rows(feeds, "initial", "shipments")
    updates = rows(feeds, "updates", "shipments")

    def stamps(shipment_id: str) -> tuple[str, str]:
        return (
            shipment(initial, shipment_id)["source_updated_at"],
            shipment(updates, shipment_id)["source_updated_at"],
        )

    newer_before, newer_after = stamps("SHP-0001")
    older_before, older_after = stamps("SHP-0002")
    same_before, same_after = stamps("SHP-0003")
    assert newer_after > newer_before
    assert older_after < older_before
    assert same_after == same_before
    assert shipment(updates, "SHP-0003") != shipment(initial, "SHP-0003")


def test_a_vehicle_never_has_two_active_shipments(feeds: Path) -> None:
    current = {r["shipment_id"]: r for r in rows(feeds, "initial", "shipments")}
    for row in rows(feeds, "updates", "shipments"):
        known = current.get(row["shipment_id"])
        if known is None or row["source_updated_at"] > known["source_updated_at"]:
            current[row["shipment_id"]] = row

    active = [r["vehicle_id"] for r in current.values() if r["status"] in ("in_transit", "delayed")]
    assert len(active) == len(set(active))


def test_same_seed_is_byte_identical_and_uses_lf(feeds: Path, tmp_path: Path) -> None:
    generate(tmp_path, seed=42, base_time=BASE)

    assert digest(tmp_path) == digest(feeds)
    assert b"\r" not in (tmp_path / "initial" / "telemetry.csv").read_bytes()


def test_another_seed_changes_the_readings(feeds: Path, tmp_path: Path) -> None:
    generate(tmp_path, seed=7, base_time=BASE)

    assert digest(tmp_path)["initial/telemetry.csv"] != digest(feeds)["initial/telemetry.csv"]


def test_committed_fixtures_are_current(feeds: Path) -> None:
    assert digest(COMMITTED) == digest(feeds)


def test_shipment_for_an_unknown_vehicle_is_resolved_by_updates(feeds: Path) -> None:
    waiting = shipment(rows(feeds, "initial", "shipments"), "SHP-0008")

    assert waiting["vehicle_id"] not in {
        r["vehicle_id"] for r in rows(feeds, "initial", "vehicles")
    }
    assert waiting["vehicle_id"] in {r["vehicle_id"] for r in rows(feeds, "updates", "vehicles")}


def test_reference_shaped_feed_has_the_dataset_headers(feeds: Path) -> None:
    observations = rows(feeds, "reference", "observations")

    assert len(observations) == 3
    # 26 dataset columns plus the label that says these rows are invented.
    assert len(observations[0]) == 27
    assert {"timestamp", "iot_temperature", "delivery_time_deviation"} <= set(observations[0])
