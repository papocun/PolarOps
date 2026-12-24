"""Catalogue of authorized query shapes. Callers choose a name; they never supply SQL."""

from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from polarops.db import json_row
from polarops.domain import Identifier, UtcDatetime


class QueryRejected(ValueError):
    """Unknown query, or parameters outside what it accepts."""


class QueryFailed(RuntimeError):
    """The database could not answer. The query text is not passed on."""


@dataclass(frozen=True)
class QueryResult:
    name: str
    rows: list[dict[str, Any]]
    truncated: bool


class _Params(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    limit: int = Field(default=100, ge=1, le=500)


class _Shipment(_Params):
    shipment_id: Identifier


class _History(_Shipment):
    since: UtcDatetime | None = None
    until: UtcDatetime | None = None

    @model_validator(mode="after")
    def _ordered(self) -> "_History":
        if self.since and self.until and self.since > self.until:
            raise ValueError("since is after until")
        return self


@dataclass(frozen=True)
class _Query:
    params: type[_Params]
    sql: str


CATALOGUE: dict[str, _Query] = {
    "active_fleet": _Query(
        _Params,
        "SELECT TOP (:fetch) * FROM semantic.v_active_fleet ORDER BY shipment_id",
    ),
    "open_incidents": _Query(
        _Params,
        "SELECT TOP (:fetch) * FROM semantic.v_open_incidents ORDER BY opened_at DESC",
    ),
    "shipment_state": _Query(
        _Shipment,
        "SELECT TOP (:fetch) * FROM semantic.v_shipment_latest_state "
        "WHERE shipment_id = :shipment_id",
    ),
    "telemetry_history": _Query(
        _History,
        "SELECT TOP (:fetch) * FROM semantic.v_telemetry_history "
        "WHERE shipment_id = :shipment_id "
        "AND (:since IS NULL OR event_ts >= :since) AND (:until IS NULL OR event_ts <= :until) "
        "ORDER BY event_ts DESC, sensor_id",
    ),
    "historical_observations": _Query(
        _Params,
        "SELECT TOP (:fetch) * FROM semantic.v_historical_observations ORDER BY event_ts DESC",
    ),
}


class FleetQueries:
    """Give this the reader engine, so the database enforces read-only access too."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def run(self, name: str, params: Mapping[str, object]) -> QueryResult:
        query = CATALOGUE.get(name) if isinstance(name, str) else None
        if query is None:
            raise QueryRejected(f"unknown query: {str(name)[:60]!r}")
        if not isinstance(params, Mapping):
            raise QueryRejected(f"{name}: parameters must be named values")
        try:
            checked = query.params.model_validate(dict(params))
        except ValidationError as error:
            fields = ", ".join(".".join(map(str, e["loc"])) for e in error.errors())
            raise QueryRejected(f"{name}: bad parameters: {fields}") from None
        values = {key: _naive_utc(value) for key, value in checked.model_dump().items()}
        # One row more than asked shows whether the result was cut.
        limit = values.pop("limit")
        values["fetch"] = limit + 1
        try:
            with self._engine.connect() as connection:
                found = connection.execute(text(query.sql), values).mappings()
                rows = [json_row(row) for row in found]
        except SQLAlchemyError as error:
            raise QueryFailed(f"{name}: {type(error).__name__}") from None
        return QueryResult(name, rows[:limit], len(rows) > limit)


def _naive_utc(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.astimezone(UTC).replace(tzinfo=None)
    return value
