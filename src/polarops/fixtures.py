"""Seeded synthetic source feeds for every ingestion scenario.

python -m polarops.fixtures data/fixtures

Three batches, loaded in order: `initial`, `appended` (new and late events), `updates`
(replays, conflicts, shipment changes). Nothing reads the clock, so a seed and a base time
always produce the same bytes. All values are invented.
"""

import csv
import random
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path

Row = dict[str, str]

DEFAULT_SEED = 42
DEFAULT_BASE = datetime(2026, 1, 15, tzinfo=UTC)
ORIGIN = "synthetic"
REFERENCE_COLUMNS = [
    "timestamp",
    "vehicle_gps_latitude",
    "vehicle_gps_longitude",
    "fuel_consumption_rate",
    "eta_variation_hours",
    "traffic_congestion_level",
    "warehouse_inventory_level",
    "loading_unloading_time",
    "handling_equipment_availability",
    "order_fulfillment_status",
    "weather_condition_severity",
    "port_congestion_level",
    "shipping_costs",
    "supplier_reliability_score",
    "lead_time_days",
    "historical_demand",
    "iot_temperature",
    "cargo_condition_status",
    "route_risk_level",
    "customs_clearance_time",
    "driver_behavior_score",
    "fatigue_monitoring_score",
    "disruption_likelihood_score",
    "delay_probability",
    "risk_classification",
    "delivery_time_deviation",
]


def generate(out_dir: Path, seed: int = DEFAULT_SEED, base_time: datetime = DEFAULT_BASE) -> None:
    rng = random.Random(seed)

    def at(hour: int) -> str:
        return (base_time + timedelta(hours=hour)).astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")

    def event(shipment_id: str, hour: int, celsius: float, sensor: str = "probe-a") -> Row:
        number = int(shipment_id[-4:])
        return {
            "source_system": "sim-telematics",
            # Only one shipment's sensor issues ids; the rest exercise the composite key.
            "source_event_id": f"EVT-{number}-{hour + 100}" if shipment_id == "SHP-0002" else "",
            "shipment_id": shipment_id,
            "sensor_id": sensor,
            "event_ts": at(hour),
            "temperature_c": f"{celsius + rng.uniform(-0.5, 0.5):.2f}",
            "latitude": f"{33.0 + number + 0.5 * hour + rng.uniform(-0.01, 0.01):.5f}",
            "longitude": f"{-118.0 + rng.uniform(-0.01, 0.01):.5f}",
            "delay_probability": f"{rng.uniform(0.05, 0.30):.3f}",
            "port_congestion_level": "",
            "risk_classification": "Low Risk",
            "data_origin": ORIGIN,
        }

    def shipment(
        number: int,
        vehicle: int,
        cargo: str,
        status: str,
        updated_hour: int = 0,
        current_eta_hour: int = 12,
        destination: str = "Fresno Cold Store",
    ) -> Row:
        return {
            "shipment_id": f"SHP-{number:04d}",
            "vehicle_id": f"VEH-{vehicle:03d}",
            "cargo_type_id": cargo,
            "status": status,
            "origin": "Harbor Depot",
            "destination": destination,
            "planned_eta": at(12),
            "current_eta": at(current_eta_hour),
            "source_updated_at": at(updated_hour),
            "data_origin": ORIGIN,
        }

    vehicles = [
        {
            "vehicle_id": f"VEH-{n:03d}",
            "registration": f"SIM-{n:03d}",
            "source_updated_at": at(0),
            "data_origin": ORIGIN,
        }
        for n in range(1, 7)
    ]
    cargo_types = [
        {
            "cargo_type_id": cargo_id,
            "name": name,
            "rule_profile": profile,
            "source_updated_at": at(0),
            "data_origin": ORIGIN,
        }
        for cargo_id, name, profile in (
            ("CT-CHILLED", "Chilled produce", "chilled"),
            ("CT-FROZEN", "Frozen goods", "frozen"),
        )
    ]
    shipments = [
        shipment(1, 1, "CT-CHILLED", "in_transit"),
        shipment(2, 2, "CT-CHILLED", "in_transit"),
        shipment(3, 3, "CT-FROZEN", "delayed", current_eta_hour=21),
        shipment(4, 4, "CT-CHILLED", "delivered"),
        shipment(5, 5, "CT-FROZEN", "cancelled"),
        shipment(6, 6, "CT-CHILLED", "planned"),
        shipment(8, 7, "CT-CHILLED", "planned"),  # its vehicle arrives in updates
    ]

    first = [event("SHP-0001", h, 3.0) for h in range(6)]
    first.append(event("SHP-0001", 2, 3.0, sensor="probe-b"))
    # Breach readings sit far outside any plausible limit; the limits live in the policy documents.
    first += [event("SHP-0002", h, 35.0 if h >= 4 else 3.0) for h in range(6)]
    first += [event("SHP-0003", h, -20.0) for h in range(4)]
    first += [event("SHP-0004", h, 3.0) for h in range(2)]
    first.append(event("SHP-0007", 1, 3.0))  # orphan until the updates batch
    first.append(event("SHP-0001", 20, 3.0) | {"temperature_c": "warm"})
    first.append(event("SHP-0001", 21, 3.0) | {"shipment_id": ""})
    first.append(event("SHP-0001", 22, 3.0) | {"latitude": "95.00000"})

    appended = [event("SHP-0001", h, 3.0) for h in (6, 7, -1)]

    replayed, original = first[0], first[1]
    changed = original | {"temperature_c": f"{float(original['temperature_c']) + 2:.2f}"}
    shipment_updates = [
        shipment(1, 1, "CT-CHILLED", "delayed", updated_hour=8, current_eta_hour=15),
        shipment(2, 2, "CT-CHILLED", "planned", updated_hour=-1),  # stale
        shipment(3, 3, "CT-FROZEN", "delayed", current_eta_hour=21, destination="Reno Cold Store"),
        shipment(7, 4, "CT-CHILLED", "in_transit", updated_hour=1),
    ]

    late_vehicle = vehicles[0] | {"vehicle_id": "VEH-007", "registration": "SIM-007"}
    # Invented rows in the shape of the external dataset, so the real file is not needed.
    observations = [
        {name: "0.5" for name in REFERENCE_COLUMNS}
        | {
            "timestamp": f"2021-01-01 {hour:02d}:00:00",
            "vehicle_gps_latitude": f"{rng.uniform(30, 50):.5f}",
            "vehicle_gps_longitude": f"{rng.uniform(-120, -70):.5f}",
            "iot_temperature": f"{rng.uniform(-10, 40):.3f}",
            "risk_classification": "Moderate Risk",
            "data_origin": ORIGIN,
        }
        for hour in range(3)
    ]

    _write(out_dir / "initial", "vehicles", vehicles)
    _write(out_dir / "updates", "vehicles", [late_vehicle])
    _write(out_dir / "reference", "observations", observations)
    _write(out_dir / "initial", "cargo_types", cargo_types)
    _write(out_dir / "initial", "shipments", shipments)
    _write(out_dir / "initial", "telemetry", first)
    _write(out_dir / "appended", "telemetry", appended)
    _write(out_dir / "updates", "shipments", shipment_updates)
    _write(out_dir / "updates", "telemetry", [replayed, changed])


def _write(folder: Path, feed: str, rows: list[Row]) -> None:
    folder.mkdir(parents=True, exist_ok=True)
    with (folder / f"{feed}.csv").open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(rows[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)


if __name__ == "__main__":
    generate(Path(sys.argv[1]))
