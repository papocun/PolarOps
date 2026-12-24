"""SQL Server store. Every statement is parameterized; table and column names are constants."""

import json
import re
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime
from decimal import Decimal
from enum import Enum
from typing import Any

from sqlalchemy import Connection, Engine, bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from polarops.db import json_row
from polarops.ingest.records import FEEDS, Prepared, digest, payload_hash
from polarops.ingest.store import (
    Counts,
    Plan,
    Quarantined,
    Snapshot,
    Stored,
    StoreError,
)

# feed -> (table, key column, columns written from the record)
TABLES: dict[str, tuple[str, str, tuple[str, ...]]] = {
    "vehicles": (
        "vehicles",
        "vehicle_id",
        ("vehicle_id", "registration", "source_updated_at", "data_origin"),
    ),
    "cargo_types": (
        "cargo_types",
        "cargo_type_id",
        ("cargo_type_id", "name", "rule_profile", "source_updated_at", "data_origin"),
    ),
    "shipments": (
        "shipments",
        "shipment_id",
        (
            "shipment_id",
            "vehicle_id",
            "cargo_type_id",
            "status",
            "origin",
            "destination",
            "planned_eta",
            "current_eta",
            "source_updated_at",
            "data_origin",
        ),
    ),
    "telemetry": (
        "telemetry_events",
        "source_event_key",
        (
            "source_system",
            "shipment_id",
            "sensor_id",
            "event_ts",
            "temperature_c",
            "latitude",
            "longitude",
            "delay_probability",
            "port_congestion_level",
            "risk_classification",
            "data_origin",
        ),
    ),
    "observations": (
        "historical.observations",
        "event_ts",
        (
            "event_ts",
            "temperature_c",
            "latitude",
            "longitude",
            "delay_probability",
            "port_congestion_level",
            "risk_classification",
            "data_origin",
        ),
    ),
}


class SqlStore:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def begin_manifest(self, uri: str, content_hash: str, feed: str) -> int:
        with _translated(), self._engine.begin() as connection:
            _lock(connection)
            # A run that died leaves its manifest running; close it before starting again.
            connection.execute(
                text(
                    "UPDATE source_manifests SET finished_at = SYSUTCDATETIME(), "
                    "status = CASE WHEN rows_read > 0 THEN 'partial' ELSE 'failed' END "
                    "WHERE source_uri = :uri AND status = 'running'"
                ),
                {"uri": uri},
            )
            return int(
                connection.execute(
                    text(
                        "INSERT INTO source_manifests (source_uri, content_hash, adapter, status) "
                        "OUTPUT inserted.manifest_id VALUES (:uri, :hash, :adapter, 'running')"
                    ),
                    {"uri": uri, "hash": content_hash, "adapter": f"csv-{feed}"},
                ).scalar_one()
            )

    def finish_manifest(self, manifest_id: int, status: str, counts: Counts) -> None:
        values = counts.as_dict()
        assignments = ", ".join(f"rows_{name} = :{name}" for name in values)
        with _translated(), self._engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE source_manifests SET status = :status, "
                    "finished_at = SYSUTCDATETIME(), "
                    f"{assignments} WHERE manifest_id = :manifest_id"
                ),
                {"status": status, "manifest_id": manifest_id, **values},
            )

    @contextmanager
    def batch(
        self,
        manifest_id: int,
        feed: str,
        source_system: str,
        keys: set[str],
        parent_keys: dict[str, set[str]],
    ) -> Iterator["_SqlBatch"]:
        with _translated(), self._engine.begin() as connection:
            _lock(connection)
            yield _SqlBatch(connection, manifest_id, feed, source_system, keys, parent_keys)

    def manifest(self, manifest_id: int) -> dict[str, Any]:
        with _translated(), self._engine.connect() as connection:
            row = connection.execute(
                text("SELECT * FROM source_manifests WHERE manifest_id = :id"),
                {"id": manifest_id},
            ).mappings()
            return dict(row.one())

    def quarantined(self) -> list[Quarantined]:
        with _translated(), self._engine.connect() as connection:
            rows = connection.execute(
                text("SELECT * FROM quarantine ORDER BY quarantine_id")
            ).mappings()
            return [
                Quarantined(
                    row["quarantine_id"],
                    row["manifest_id"],
                    row["feed"],
                    row["source_system"],
                    row["row_ref"],
                    row["row_hash"],
                    row["kind"],
                    row["reason"],
                    json.loads(row["raw_payload"]),
                    row["existing_key"],
                    row["resolution"],
                    row["previous_payload"],
                    row["previous_hash"],
                )
                for row in rows
            ]

    def dismiss(self, quarantine_id: int) -> None:
        with _translated(), self._engine.begin() as connection:
            _lock(connection)
            changed = connection.execute(
                text(
                    "UPDATE quarantine SET resolution = 'dismissed', "
                    "resolved_at = SYSUTCDATETIME() OUTPUT inserted.quarantine_id "
                    "WHERE quarantine_id = :id AND resolution IS NULL"
                ),
                {"id": quarantine_id},
            ).all()
            if not changed:
                raise ValueError(f"entry {quarantine_id} is already resolved")

    def records(self, feed: str) -> list[dict[str, Any]]:
        table = TABLES[feed][0]
        with _translated(), self._engine.connect() as connection:
            rows = connection.execute(text(f"SELECT * FROM {table}")).mappings()
            return [json_row(row) for row in rows]

    def close(self) -> None:
        self._engine.dispose()


@contextmanager
def _translated() -> Iterator[None]:
    try:
        yield
    except SQLAlchemyError as error:
        # The driver message can quote row values, so keep only the error type and SQLSTATE.
        raise StoreError(_summary(error)) from None


def _summary(error: SQLAlchemyError) -> str:
    args = getattr(getattr(error, "orig", None), "args", ())
    state = str(args[0]) if args else ""
    name = type(error).__name__
    return f"{name} {state}" if re.fullmatch(r"[0-9A-Z]{5}", state) else name


def _lock(connection: Connection) -> None:
    """One writer at a time, so the rows read for planning cannot change before the write."""
    # With autocommit off, ODBC opens the transaction only when a table is touched, and the
    # lock below needs an open one.
    connection.execute(text("SELECT TOP (1) manifest_id FROM source_manifests")).all()
    result = connection.execute(
        text(
            "SET NOCOUNT ON; DECLARE @result int; "
            "EXEC @result = sp_getapplock @Resource = 'polarops_ingest', "
            "@LockMode = 'Exclusive', @LockOwner = 'Transaction', @LockTimeout = 30000, "
            # Only loaders and admins may take it, so a reader cannot stall ingestion.
            "@DbPrincipal = 'polarops_loader'; "
            "SELECT @result"
        )
    ).scalar_one()
    # The setting outlives the transaction on a pooled connection and hides row counts.
    connection.exec_driver_sql("SET NOCOUNT OFF")
    if result == -1:
        raise StoreError("another ingestion is running")
    if result < 0:
        raise StoreError(f"could not take the ingestion lock ({result})")


class _SqlBatch:
    def __init__(
        self,
        connection: Connection,
        manifest_id: int,
        feed: str,
        source_system: str,
        keys: set[str],
        parent_keys: dict[str, set[str]],
    ) -> None:
        self._connection = connection
        self._manifest_id = manifest_id
        self._feed = feed
        self._source_system = source_system
        self.snapshot = Snapshot(
            existing=self._existing(keys),
            parents={
                parent: self._present(parent, wanted) for parent, wanted in parent_keys.items()
            },
            replaced=self._replaced(),
        )

    def apply(self, plan: Plan) -> None:
        table, key_column, columns = TABLES[self._feed]
        if plan.inserts:
            values = [self._values(row) for row in plan.inserts]
            names = list(values[0])
            self._connection.execute(
                text(
                    f"INSERT INTO {table} ({', '.join(names)}) "
                    f"VALUES ({', '.join(':' + name for name in names)})"
                ),
                values,
            )
        for row in plan.updates:
            self._overwrite(row)
        conflicted = [r.row for r in plan.rejected if r.kind == "conflict"]
        self._close_orphans(plan.settled, "loaded")
        self._close_orphans(conflicted, "superseded")
        self._add_counts(plan.counts)
        for rejected in plan.rejected:
            parameters = {
                "manifest_id": self._manifest_id,
                "source_system": self._source_system,
                "feed": self._feed,
                "row_hash": rejected.row.row_hash,
                "reason": rejected.reason,
                "row_ref": rejected.row.row_ref,
                "kind": rejected.kind,
                "raw_payload": json.dumps(rejected.row.raw),
                "existing_key": rejected.existing_key,
                "previous_payload": rejected.existing_payload,
                "previous_hash": rejected.existing_hash,
            }
            # An open entry tracks the version its row clashes with now.
            self._connection.execute(
                text(
                    "UPDATE quarantine SET previous_payload = :previous_payload, "
                    "previous_hash = :previous_hash WHERE source_system = :source_system "
                    "AND feed = :feed AND row_hash = :row_hash AND reason = :reason "
                    "AND resolution IS NULL"
                ),
                parameters,
            )
            self._connection.execute(
                text(
                    "INSERT INTO quarantine (manifest_id, source_system, feed, row_hash, reason, "
                    "row_ref, kind, raw_payload, existing_key, previous_payload, previous_hash) "
                    "SELECT :manifest_id, :source_system, :feed, :row_hash, :reason, "
                    ":row_ref, :kind, :raw_payload, :existing_key, :previous_payload, "
                    ":previous_hash "
                    "WHERE NOT EXISTS (SELECT 1 FROM quarantine WHERE "
                    "source_system = :source_system AND feed = :feed "
                    "AND row_hash = :row_hash AND reason = :reason)"
                ),
                parameters,
            )

    def _add_counts(self, counts: Counts) -> None:
        values = counts.as_dict()
        assignments = ", ".join(f"rows_{name} = rows_{name} + :{name}" for name in values)
        # A newer run of the same source may have closed this one before any batch committed.
        assignments += ", status = CASE WHEN status = 'failed' THEN 'partial' ELSE status END"
        self._connection.execute(
            text(f"UPDATE source_manifests SET {assignments} WHERE manifest_id = :manifest_id"),
            {"manifest_id": self._manifest_id, **values},
        )

    def replace(self, entry: Quarantined, row: Prepared) -> None:
        # Read again under the lock: another operator may have resolved it.
        current = self._connection.execute(
            text(
                "SELECT resolution, previous_hash, existing_key, row_hash, raw_payload "
                "FROM quarantine WHERE quarantine_id = :id"
            ),
            {"id": entry.quarantine_id},
        ).one()
        if current.resolution:
            raise ValueError(f"entry {entry.quarantine_id} is already resolved")
        # The loader can write this table, so check the row is still the one that clashed.
        stored_raw = digest(json.loads(current.raw_payload))
        if stored_raw != current.row_hash or row.key != current.existing_key:
            raise ValueError("the quarantined row was edited; dismiss it and reload the file")
        if self._stored_hash(str(current.existing_key)) != current.previous_hash:
            raise ValueError("the stored row changed since the conflict; dismiss or reload")
        self._overwrite(row)
        self._connection.execute(
            text(
                "UPDATE quarantine SET resolution = 'replaced', resolved_at = SYSUTCDATETIME() "
                "WHERE quarantine_id = :id"
            ),
            {"id": entry.quarantine_id},
        )

    def _values(self, row: Prepared) -> dict[str, Any]:
        assert row.record is not None
        _, _, columns = TABLES[self._feed]
        data = row.record.model_dump()
        values = {name: _to_db(data[name]) for name in columns}
        values["manifest_id"] = self._manifest_id
        if self._feed == "telemetry":
            values["source_event_key"] = row.key
            values["payload_hash"] = row.payload_hash
        if self._feed == "observations":
            values["source_system"] = self._source_system
            values["payload"] = json.dumps(row.raw)
        return values

    def _overwrite(self, row: Prepared) -> None:
        table, key_column, _ = TABLES[self._feed]
        if self._feed == "shipments":
            self._connection.execute(
                text(
                    "INSERT INTO shipment_history (shipment_id, previous_status, "
                    "previous_current_eta, previous_source_updated_at, manifest_id) "
                    "SELECT shipment_id, status, current_eta, source_updated_at, :manifest_id "
                    "FROM shipments WHERE shipment_id = :key"
                ),
                {"manifest_id": self._manifest_id, "key": row.key},
            )
        values = self._values(row)
        fixed = {key_column, "source_system"}
        assignments = ", ".join(f"{name} = :{name}" for name in values if name not in fixed)
        where, parameters = self._where_key(row.key)
        self._connection.execute(
            text(f"UPDATE {table} SET {assignments} WHERE {where}"), values | parameters
        )

    def _where_key(self, key: str) -> tuple[str, dict[str, Any]]:
        _, key_column, _ = TABLES[self._feed]
        if self._feed == "telemetry":
            clause = "source_system = :source_system AND source_event_key = :wanted_key"
        elif self._feed == "observations":
            clause = "source_system = :source_system AND event_ts = :wanted_key"
        else:
            clause = f"{key_column} = :wanted_key"
        wanted: Any = _to_db(datetime.fromisoformat(key)) if self._feed == "observations" else key
        return clause, {"wanted_key": wanted, "source_system": self._source_system}

    def _stored_hash(self, key: str) -> str:
        table = TABLES[self._feed][0]
        where, parameters = self._where_key(key)
        row = dict(
            self._connection.execute(text(f"SELECT * FROM {table} WHERE {where}"), parameters)
            .mappings()
            .one()
        )
        if self._feed == "telemetry":
            return str(row["payload_hash"])
        return payload_hash(_record_from(self._feed, row))

    def _existing(self, keys: set[str]) -> dict[str, Stored]:
        if not keys:
            return {}
        table, key_column, _ = TABLES[self._feed]
        wanted: list[Any] = sorted(keys)
        scope = ""
        if self._feed in ("telemetry", "observations"):
            scope = "source_system = :source_system AND "
        if self._feed == "observations":
            wanted = [_to_db(datetime.fromisoformat(key)) for key in wanted]
        statement = text(f"SELECT * FROM {table} WHERE {scope}{key_column} IN :keys").bindparams(
            bindparam("keys", expanding=True)
        )
        rows = self._connection.execute(
            statement, {"keys": wanted, "source_system": self._source_system}
        ).mappings()
        found: dict[str, Stored] = {}
        for row in rows:
            if self._feed == "telemetry":
                found[row["source_event_key"]] = Stored(
                    row["payload_hash"], payload=json.dumps(json_row(row))
                )
                continue
            record = _record_from(self._feed, dict(row))
            found[FEEDS[self._feed].key(record)] = Stored(
                payload_hash(record),
                getattr(record, "source_updated_at", None),
                # Observations keep the raw row, which has more precision than the model.
                row["payload"] if self._feed == "observations" else record.model_dump_json(),
            )
        return found

    def _present(self, parent: str, wanted: set[str]) -> set[str]:
        table, key_column, _ = TABLES[parent]
        statement = text(
            f"SELECT {key_column} FROM {table} WHERE {key_column} IN :keys"
        ).bindparams(bindparam("keys", expanding=True))
        return set(self._connection.execute(statement, {"keys": sorted(wanted)}).scalars())

    def _replaced(self) -> set[tuple[str, str]]:
        rows = self._connection.execute(
            text(
                "SELECT existing_key, previous_hash FROM quarantine WHERE feed = :feed "
                "AND source_system = :source_system AND resolution = 'replaced'"
            ),
            {"feed": self._feed, "source_system": self._source_system},
        )
        return {(key, previous) for key, previous in rows}

    def _close_orphans(self, rows: list[Prepared], resolution: str) -> None:
        if not rows:
            return
        statement = text(
            "UPDATE quarantine SET resolution = :resolution, resolved_at = SYSUTCDATETIME() "
            "WHERE kind = 'orphan' AND feed = :feed AND source_system = :source_system "
            "AND row_hash IN :hashes "
            "AND resolution IS NULL"
        ).bindparams(bindparam("hashes", expanding=True))
        self._connection.execute(
            statement,
            {
                "resolution": resolution,
                "feed": self._feed,
                "source_system": self._source_system,
                "hashes": [row.row_hash for row in rows],
            },
        )


def _record_from(feed: str, row: dict[str, Any]) -> Any:
    model = FEEDS[feed].model
    if feed == "observations":
        return model.model_validate(json.loads(row["payload"]))
    values = {name: _from_db(value) for name, value in row.items() if name != "manifest_id"}
    return model.model_validate(values)


def _to_db(value: Any) -> Any:
    # Bind decimals exactly; a float could be rounded differently by the driver.
    if isinstance(value, float):
        return Decimal(str(value))
    # datetime2 has no zone, so everything is stored as naive UTC.
    if isinstance(value, datetime):
        return value.astimezone(UTC).replace(tzinfo=None) if value.tzinfo else value
    return value.value if isinstance(value, Enum) else value


def _from_db(value: Any) -> Any:
    if isinstance(value, datetime):
        return value.replace(tzinfo=UTC)
    return float(value) if isinstance(value, Decimal) else value
