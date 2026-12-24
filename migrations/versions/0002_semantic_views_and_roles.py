"""Semantic views over the operational tables, and the loader and reader roles.

Revision ID: 0002
"""

from alembic import op

revision = "0002"
down_revision = "0001"

LATEST_STATE = """
CREATE VIEW semantic.v_shipment_latest_state AS
SELECT s.shipment_id, s.status, s.origin, s.destination, s.planned_eta, s.current_eta,
       s.vehicle_id, v.registration, s.cargo_type_id, c.name AS cargo_type, c.rule_profile,
       s.source_updated_at, s.data_origin,
       e.event_ts, e.ingested_at, e.sensor_id, e.temperature_c, e.latitude, e.longitude,
       e.delay_probability, e.port_congestion_level, e.risk_classification,
       e.data_origin AS reading_data_origin
FROM dbo.shipments AS s
JOIN dbo.vehicles AS v ON v.vehicle_id = s.vehicle_id
JOIN dbo.cargo_types AS c ON c.cargo_type_id = s.cargo_type_id
OUTER APPLY (
    SELECT TOP (1) * FROM dbo.telemetry_events AS t
    WHERE t.shipment_id = s.shipment_id
    -- The sensor and id only break ties, so the answer is the same every time.
    ORDER BY t.event_ts DESC, t.ingested_at DESC, t.sensor_id, t.event_id DESC
) AS e
"""

ACTIVE_FLEET = """
CREATE VIEW semantic.v_active_fleet AS
SELECT * FROM semantic.v_shipment_latest_state WHERE status IN ('in_transit', 'delayed')
"""

TELEMETRY_HISTORY = """
CREATE VIEW semantic.v_telemetry_history AS
SELECT event_id, shipment_id, sensor_id, event_ts, ingested_at, temperature_c, latitude,
       longitude, delay_probability, port_congestion_level, risk_classification,
       source_system, data_origin
FROM dbo.telemetry_events
"""

HISTORICAL = """
CREATE VIEW semantic.v_historical_observations AS
SELECT source_system, event_ts, temperature_c, latitude, longitude, delay_probability,
       port_congestion_level, risk_classification, data_origin
FROM historical.observations
"""


def upgrade() -> None:
    op.execute("CREATE SCHEMA semantic")
    for view in (LATEST_STATE, ACTIVE_FLEET, TELEMETRY_HISTORY, HISTORICAL):
        op.execute(view)

    op.execute("CREATE ROLE polarops_loader")
    op.execute("CREATE ROLE polarops_reader")
    for table in ("vehicles", "cargo_types", "shipments", "source_manifests", "quarantine"):
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON dbo.{table} TO polarops_loader")
    for table in ("dbo.shipment_history", "dbo.telemetry_events", "historical.observations"):
        op.execute(f"GRANT SELECT, INSERT ON {table} TO polarops_loader")
    op.execute("DENY UPDATE, DELETE ON dbo.telemetry_events TO polarops_loader")
    # Views and tables share an owner, so the reader needs no rights on the tables.
    op.execute("GRANT SELECT ON SCHEMA::semantic TO polarops_reader")
