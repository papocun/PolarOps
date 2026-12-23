"""Data contracts: what a source row must satisfy to become a domain record."""

from datetime import UTC, datetime
from typing import Any

import pytest
from pydantic import ValidationError

from polarops.domain import (
    CargoType,
    DataOrigin,
    HistoricalObservation,
    Shipment,
    ShipmentStatus,
    TelemetryEvent,
    Vehicle,
)

pytestmark = pytest.mark.unit


def telemetry_row(**changes: Any) -> dict[str, Any]:
    row = {
        "source_system": "sim",
        "source_event_id": "",
        "shipment_id": "SHP-0001",
        "sensor_id": "probe-a",
        "event_ts": "2026-01-15T06:00:00+05:30",
        "temperature_c": "3.5",
        "latitude": "34.05",
        "longitude": "-118.25",
        "delay_probability": "",
        "port_congestion_level": "",
        "risk_classification": "",
        "data_origin": "synthetic",
    }
    return row | changes


def shipment_row(**changes: Any) -> dict[str, Any]:
    row = {
        "shipment_id": "SHP-0001",
        "vehicle_id": "VEH-001",
        "cargo_type_id": "CT-CHILLED",
        "status": "in_transit",
        "origin": "Long Beach",
        "destination": "Fresno",
        "planned_eta": "2026-01-15T12:00:00Z",
        "current_eta": "",
        "source_updated_at": "2026-01-15T00:00:00Z",
        "data_origin": "synthetic",
    }
    return row | changes


def test_telemetry_row_parses_strings_and_normalizes_time_to_utc() -> None:
    event = TelemetryEvent.model_validate(telemetry_row())

    assert event.event_ts == datetime(2026, 1, 15, 0, 30, tzinfo=UTC)
    assert event.temperature_c == 3.5
    assert event.data_origin is DataOrigin.SYNTHETIC


def test_blank_optional_fields_are_absent_not_zero() -> None:
    event = TelemetryEvent.model_validate(telemetry_row())

    assert event.source_event_id is None
    assert event.delay_probability is None
    assert event.port_congestion_level is None


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("shipment_id", ""),
        ("sensor_id", ""),
        ("event_ts", "2026-01-15T06:00:00"),
        ("temperature_c", "warm"),
        ("temperature_c", "nan"),
        ("temperature_c", "71"),
        ("latitude", "91"),
        ("longitude", "-181"),
        ("delay_probability", "1.5"),
        ("data_origin", "made_up"),
    ],
)
def test_invalid_telemetry_is_rejected_naming_the_field(field: str, value: str) -> None:
    with pytest.raises(ValidationError) as error:
        TelemetryEvent.model_validate(telemetry_row(**{field: value}))

    assert error.value.errors()[0]["loc"] == (field,)


def test_unknown_column_is_rejected() -> None:
    with pytest.raises(ValidationError):
        TelemetryEvent.model_validate(telemetry_row(temperatur_c="3"))


def test_shipment_status_is_a_closed_set() -> None:
    assert Shipment.model_validate(shipment_row()).status is ShipmentStatus.IN_TRANSIT
    with pytest.raises(ValidationError):
        Shipment.model_validate(shipment_row(status="teleporting"))


def test_only_in_transit_and_delayed_shipments_are_active() -> None:
    active = {status for status in ShipmentStatus if status.is_active}

    assert active == {ShipmentStatus.IN_TRANSIT, ShipmentStatus.DELAYED}


@pytest.mark.parametrize(
    "value",
    ["5", "1700000000", "2026-01-15", "0001-01-01T00:00:00+05:00", "9999-12-31T23:00:00-05:00"],
)
def test_only_in_range_iso_times_with_a_zone_are_accepted(value: str) -> None:
    with pytest.raises(ValidationError) as error:
        TelemetryEvent.model_validate(telemetry_row(event_ts=value))

    assert error.value.errors()[0]["loc"] == ("event_ts",)


def test_values_are_rounded_to_stored_precision() -> None:
    event = TelemetryEvent.model_validate(
        telemetry_row(
            event_ts="2026-01-15T00:00:00.123999Z",
            temperature_c="3.14159",
            latitude="34.0500049",
            delay_probability="0.12345",
        )
    )

    assert event.event_ts == datetime(2026, 1, 15, 0, 0, 0, 123000, tzinfo=UTC)
    assert (event.temperature_c, event.latitude, event.delay_probability) == (3.14, 34.05, 0.123)


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("port_congestion_level", "10.5"),
        ("risk_classification", "Severe"),
        ("sensor_id", "probe a"),
        ("shipment_id", "S" * 65),
    ],
)
def test_more_telemetry_limits(field: str, value: str) -> None:
    with pytest.raises(ValidationError) as error:
        TelemetryEvent.model_validate(telemetry_row(**{field: value}))

    assert error.value.errors()[0]["loc"] == (field,)


def test_vehicle_and_cargo_type_require_their_fields() -> None:
    stamp = {"source_updated_at": "2026-01-15T00:00:00Z", "data_origin": "synthetic"}

    with pytest.raises(ValidationError):
        Vehicle.model_validate({"vehicle_id": "VEH-001", "registration": "", **stamp})
    with pytest.raises(ValidationError):
        CargoType.model_validate(
            {"cargo_type_id": "CT-1", "name": "x", "rule_profile": "a b", **stamp}
        )


def test_reference_observation_keeps_the_source_columns_and_reads_naive_time_as_utc() -> None:
    observation = HistoricalObservation.model_validate(
        {
            "timestamp": "2021-01-01 05:00:00",
            "vehicle_gps_latitude": "40.5",
            "vehicle_gps_longitude": "-77.25",
            "iot_temperature": "0.575",
            "port_congestion_level": "1.5",
            "delay_probability": "0.8",
            "risk_classification": "High Risk",
            "shipping_costs": "456.5",
        }
    )

    assert observation.event_ts == datetime(2021, 1, 1, 5, tzinfo=UTC)
    assert observation.data_origin is DataOrigin.HISTORICAL
    assert observation.model_extra == {"shipping_costs": "456.5"}


def observation_row(**changes: Any) -> dict[str, Any]:
    row = {
        "timestamp": "2021-01-01 05:00:00",
        "vehicle_gps_latitude": "40.5",
        "vehicle_gps_longitude": "-77.25",
        "iot_temperature": "1",
        "port_congestion_level": "1",
        "delay_probability": "0.5",
        "risk_classification": "Low Risk",
    }
    return row | changes


@pytest.mark.parametrize("value", ["5", "1700000000", "2021-01-01", "soon"])
def test_reference_time_must_be_a_date_and_time(value: str) -> None:
    with pytest.raises(ValidationError) as error:
        HistoricalObservation.model_validate(observation_row(timestamp=value))

    assert error.value.errors()[0]["loc"] == ("timestamp",)


def test_reference_rows_cannot_be_labelled_live() -> None:
    with pytest.raises(ValidationError):
        HistoricalObservation.model_validate(observation_row(data_origin="live"))
