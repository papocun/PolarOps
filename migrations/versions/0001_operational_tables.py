"""Operational tables: reference data, telemetry, historical observations, lineage, quarantine.

Revision ID: 0001
"""

from alembic import op

revision = "0001"
down_revision = None

# Identifiers are case-sensitive, like the contracts.
ID = "nvarchar(64) COLLATE Latin1_General_100_BIN2"
KEY = "nvarchar(200) COLLATE Latin1_General_100_BIN2"
ORIGIN = "varchar(10) NOT NULL CHECK (data_origin IN ('historical','synthetic','live'))"
COUNTERS = (
    "read",
    "inserted",
    "duplicate",
    "conflict",
    "updated",
    "invalid",
    "orphan",
    "stale",
    "rolled_back",
)


def upgrade() -> None:
    counters = ",\n".join(
        f"  rows_{name} int NOT NULL DEFAULT 0 CHECK (rows_{name} >= 0)" for name in COUNTERS
    )
    op.execute(f"""
CREATE TABLE source_manifests (
  manifest_id bigint IDENTITY PRIMARY KEY,
  source_uri nvarchar(400) NOT NULL,
  content_hash char(64) NOT NULL,
  adapter {ID} NOT NULL,
  status varchar(10) NOT NULL CHECK (status IN ('running','complete','partial','failed')),
  started_at datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
  finished_at datetime2(3) NULL,
{counters}
)""")
    op.execute(f"""
CREATE TABLE vehicles (
  vehicle_id {ID} NOT NULL PRIMARY KEY,
  registration nvarchar(200) NOT NULL,
  source_updated_at datetime2(3) NOT NULL,
  data_origin {ORIGIN},
  manifest_id bigint NOT NULL REFERENCES source_manifests
)""")
    op.execute(f"""
CREATE TABLE cargo_types (
  cargo_type_id {ID} NOT NULL PRIMARY KEY,
  name nvarchar(200) NOT NULL,
  rule_profile {ID} NOT NULL,
  source_updated_at datetime2(3) NOT NULL,
  data_origin {ORIGIN},
  manifest_id bigint NOT NULL REFERENCES source_manifests
)""")
    op.execute(f"""
CREATE TABLE shipments (
  shipment_id {ID} NOT NULL PRIMARY KEY,
  vehicle_id {ID} NOT NULL REFERENCES vehicles,
  cargo_type_id {ID} NOT NULL REFERENCES cargo_types,
  status varchar(12) NOT NULL
    CHECK (status IN ('planned','in_transit','delayed','delivered','cancelled')),
  origin nvarchar(200) NOT NULL,
  destination nvarchar(200) NOT NULL,
  planned_eta datetime2(3) NOT NULL,
  current_eta datetime2(3) NULL,
  source_updated_at datetime2(3) NOT NULL,
  data_origin {ORIGIN},
  manifest_id bigint NOT NULL REFERENCES source_manifests
)""")
    op.execute(f"""
CREATE TABLE shipment_history (
  history_id bigint IDENTITY PRIMARY KEY,
  shipment_id {ID} NOT NULL REFERENCES shipments,
  previous_status varchar(12) NOT NULL,
  previous_current_eta datetime2(3) NULL,
  previous_source_updated_at datetime2(3) NOT NULL,
  manifest_id bigint NOT NULL REFERENCES source_manifests
)""")
    op.execute(f"""
CREATE TABLE telemetry_events (
  event_id bigint IDENTITY PRIMARY KEY,
  source_system {ID} NOT NULL,
  source_event_key {KEY} NOT NULL,
  shipment_id {ID} NOT NULL REFERENCES shipments,
  sensor_id {ID} NOT NULL,
  event_ts datetime2(3) NOT NULL,
  ingested_at datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
  temperature_c decimal(5,2) NOT NULL CHECK (temperature_c BETWEEN -60 AND 70),
  latitude decimal(8,5) NOT NULL CHECK (latitude BETWEEN -90 AND 90),
  longitude decimal(8,5) NOT NULL CHECK (longitude BETWEEN -180 AND 180),
  delay_probability decimal(4,3) NULL CHECK (delay_probability BETWEEN 0 AND 1),
  port_congestion_level decimal(4,2) NULL CHECK (port_congestion_level BETWEEN 0 AND 10),
  risk_classification varchar(20) NULL
    CHECK (risk_classification IN ('Low Risk','Moderate Risk','High Risk')),
  payload_hash char(64) NOT NULL,
  data_origin {ORIGIN},
  manifest_id bigint NOT NULL REFERENCES source_manifests,
  CONSTRAINT uq_telemetry_identity UNIQUE (source_system, source_event_key)
)""")
    op.execute("CREATE INDEX ix_telemetry_shipment ON telemetry_events (shipment_id, event_ts)")
    op.execute("CREATE SCHEMA historical")
    op.execute(f"""
CREATE TABLE historical.observations (
  source_system {ID} NOT NULL,
  event_ts datetime2(3) NOT NULL,
  temperature_c decimal(5,2) NOT NULL,
  latitude decimal(8,5) NOT NULL,
  longitude decimal(8,5) NOT NULL,
  delay_probability decimal(4,3) NOT NULL,
  port_congestion_level decimal(4,2) NOT NULL,
  risk_classification varchar(20) NOT NULL,
  payload nvarchar(max) NOT NULL CHECK (ISJSON(payload) = 1),
  data_origin varchar(10) NOT NULL CHECK (data_origin IN ('historical','synthetic')),
  manifest_id bigint NOT NULL REFERENCES source_manifests,
  CONSTRAINT pk_observations PRIMARY KEY (source_system, event_ts)
)""")
    op.execute(f"""
CREATE TABLE quarantine (
  quarantine_id bigint IDENTITY PRIMARY KEY,
  manifest_id bigint NOT NULL REFERENCES source_manifests,
  source_system {ID} NOT NULL,
  feed varchar(16) NOT NULL
    CHECK (feed IN ('vehicles','cargo_types','shipments','telemetry','observations')),
  row_hash char(64) NOT NULL,
  reason nvarchar(200) NOT NULL,
  row_ref int NOT NULL,
  kind varchar(10) NOT NULL CHECK (kind IN ('invalid','conflict','orphan')),
  raw_payload nvarchar(max) NOT NULL,
  existing_key {KEY} NULL,
  resolution varchar(10) NULL CHECK (resolution IN ('dismissed','replaced','loaded')),
  previous_payload nvarchar(max) NULL,
  previous_hash char(64) NULL,
  resolved_at datetime2(3) NULL,
  CONSTRAINT uq_quarantine_row UNIQUE (source_system, feed, row_hash, reason)
)""")
