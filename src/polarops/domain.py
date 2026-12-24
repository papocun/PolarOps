"""Data contracts for source rows. Parsing happens here, once; code inside trusts these types."""

import re
from datetime import UTC, datetime
from enum import StrEnum
from typing import Annotated, Any, Literal

from pydantic import (
    AfterValidator,
    AwareDatetime,
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    StringConstraints,
    field_validator,
)

_ISO_WITH_ZONE = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})"
)


def _iso_with_zone(value: Any) -> Any:
    # Without this, numbers and digit strings are read as Unix timestamps.
    if isinstance(value, datetime) or (isinstance(value, str) and _ISO_WITH_ZONE.fullmatch(value)):
        return value
    raise ValueError("expected an ISO 8601 date and time with a zone")


_ISO_ZONE_OPTIONAL = re.compile(
    r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}(:\d{2}(\.\d+)?)?(Z|[+-]\d{2}:?\d{2})?"
)


def _iso_date_and_time(value: Any) -> Any:
    if isinstance(value, datetime) or (
        isinstance(value, str) and _ISO_ZONE_OPTIONAL.fullmatch(value)
    ):
        return value
    raise ValueError("expected an ISO 8601 date and time")


def iso(moment: datetime) -> str:
    return moment.isoformat(timespec="milliseconds").replace("+00:00", "Z")


def _as_utc_milliseconds(value: datetime) -> datetime:
    try:
        utc = value.astimezone(UTC)
    except OverflowError as error:
        raise ValueError("time is out of range") from error
    return utc.replace(microsecond=utc.microsecond // 1000 * 1000)


def _rounded(places: int) -> AfterValidator:
    """Match the column precision, so hashes and keys agree with what is stored."""
    # Adding 0.0 turns -0.0 into 0.0.
    return AfterValidator(lambda value: round(value, places) + 0.0)


UtcDatetime = Annotated[
    AwareDatetime, BeforeValidator(_iso_with_zone), AfterValidator(_as_utc_milliseconds)
]
Identifier = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")]


def _fits_column(value: str) -> str:
    # nvarchar(200) holds 200 UTF-16 units, not 200 characters.
    if len(value.encode("utf-16-le")) > 400:
        raise ValueError("longer than 200 UTF-16 units")
    return value


Text = Annotated[str, StringConstraints(min_length=1, max_length=200), AfterValidator(_fits_column)]

Celsius = Annotated[float, Field(ge=-60, le=70, allow_inf_nan=False), _rounded(2)]
Latitude = Annotated[float, Field(ge=-90, le=90, allow_inf_nan=False), _rounded(5)]
Longitude = Annotated[float, Field(ge=-180, le=180, allow_inf_nan=False), _rounded(5)]
Probability = Annotated[float, Field(ge=0, le=1, allow_inf_nan=False), _rounded(3)]
CongestionLevel = Annotated[float, Field(ge=0, le=10, allow_inf_nan=False), _rounded(2)]


class DataOrigin(StrEnum):
    HISTORICAL = "historical"
    SYNTHETIC = "synthetic"
    LIVE = "live"


class ShipmentStatus(StrEnum):
    PLANNED = "planned"
    IN_TRANSIT = "in_transit"
    DELAYED = "delayed"
    DELIVERED = "delivered"
    CANCELLED = "cancelled"


class RiskClassification(StrEnum):
    LOW = "Low Risk"
    MODERATE = "Moderate Risk"
    HIGH = "High Risk"


class SourceRecord(BaseModel):
    """A row from a source file. Blank cells mean absent, unknown columns are errors."""

    model_config = ConfigDict(extra="forbid", frozen=True, str_strip_whitespace=True)

    @field_validator("*", mode="before")
    @classmethod
    def _blank_is_absent(cls, value: Any) -> Any:
        return None if isinstance(value, str) and not value.strip() else value


class Vehicle(SourceRecord):
    vehicle_id: Identifier
    registration: Text
    source_updated_at: UtcDatetime
    data_origin: DataOrigin


class CargoType(SourceRecord):
    cargo_type_id: Identifier
    name: Text
    rule_profile: Identifier
    source_updated_at: UtcDatetime
    data_origin: DataOrigin


class Shipment(SourceRecord):
    shipment_id: Identifier
    vehicle_id: Identifier
    cargo_type_id: Identifier
    status: ShipmentStatus
    origin: Text
    destination: Text
    planned_eta: UtcDatetime
    current_eta: UtcDatetime | None = None
    source_updated_at: UtcDatetime
    data_origin: DataOrigin


class TelemetryEvent(SourceRecord):
    source_system: Identifier
    source_event_id: Identifier | None = None
    shipment_id: Identifier
    sensor_id: Identifier
    event_ts: UtcDatetime
    temperature_c: Celsius
    latitude: Latitude
    longitude: Longitude
    delay_probability: Probability | None = None
    port_congestion_level: CongestionLevel | None = None
    risk_classification: RiskClassification | None = None
    data_origin: DataOrigin


class HistoricalObservation(BaseModel):
    """A row of the external reference dataset. It has no shipment; unused columns are kept."""

    model_config = ConfigDict(extra="allow", frozen=True, str_strip_whitespace=True)

    # The dataset gives no zone. Reading its times as UTC is an assumption.
    event_ts: Annotated[
        datetime,
        BeforeValidator(_iso_date_and_time),
        AfterValidator(lambda v: _as_utc_milliseconds(v if v.tzinfo else v.replace(tzinfo=UTC))),
    ] = Field(alias="timestamp")
    temperature_c: Celsius = Field(alias="iot_temperature")
    latitude: Latitude = Field(alias="vehicle_gps_latitude")
    longitude: Longitude = Field(alias="vehicle_gps_longitude")
    delay_probability: Probability
    port_congestion_level: CongestionLevel
    risk_classification: RiskClassification
    data_origin: Literal[DataOrigin.HISTORICAL, DataOrigin.SYNTHETIC] = DataOrigin.HISTORICAL
