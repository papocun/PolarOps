"""Rule evaluations, incidents, approvals, simulated actions and the audit log.

Revision ID: 0006
"""

from alembic import op

revision = "0006"
down_revision = "0005"

ID = "nvarchar(64) COLLATE Latin1_General_100_BIN2"


def upgrade() -> None:
    op.execute(f"""
CREATE TABLE dbo.rule_evaluations (
  event_id bigint NOT NULL REFERENCES dbo.telemetry_events,
  rule_id {ID} NOT NULL,
  rule_version int NOT NULL,
  payload_hash char(64) NOT NULL,
  breach bit NOT NULL,
  evaluated_at datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
  PRIMARY KEY (event_id, rule_id, rule_version, payload_hash)
)""")
    op.execute(f"""
CREATE TABLE dbo.incidents (
  incident_id bigint IDENTITY PRIMARY KEY,
  shipment_id {ID} NOT NULL REFERENCES dbo.shipments,
  sensor_id {ID} NOT NULL,
  opening_event_id bigint NOT NULL REFERENCES dbo.telemetry_events,
  rule_id {ID} NOT NULL,
  rule_version int NOT NULL,
  severity varchar(10) NOT NULL CHECK (severity IN ('excursion', 'incident')),
  status varchar(6) NOT NULL CHECK (status IN ('open', 'closed')),
  opened_at datetime2(3) NOT NULL,
  closed_at datetime2(3) NULL,
  policy_unverified bit NOT NULL,
  UNIQUE (opening_event_id, rule_id, rule_version)
)""")
    op.execute(f"""
CREATE TABLE dbo.approvals (
  approval_id char(36) NOT NULL PRIMARY KEY,
  session_id {ID} NOT NULL,
  action varchar(40) NOT NULL,
  payload nvarchar(max) NOT NULL,
  status varchar(8) NOT NULL DEFAULT 'pending'
    CHECK (status IN ('pending', 'approved', 'rejected')),
  requested_at datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME(),
  decided_at datetime2(3) NULL
)""")
    op.execute("""
CREATE TABLE dbo.actions (
  approval_id char(36) NOT NULL PRIMARY KEY REFERENCES dbo.approvals,
  recorded nvarchar(max) NOT NULL,
  recorded_at datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME()
)""")
    op.execute("CREATE SCHEMA audit")
    op.execute(f"""
CREATE TABLE audit.events (
  audit_id char(36) NOT NULL PRIMARY KEY,
  session_id {ID} NOT NULL,
  request_id char(36) NOT NULL,
  type varchar(30) NOT NULL,
  tool nvarchar(60) NULL,
  input nvarchar(max) NULL,
  output nvarchar(max) NULL,
  rule_ids nvarchar(max) NULL,
  chunk_ids nvarchar(max) NULL,
  at datetime2(3) NOT NULL DEFAULT SYSUTCDATETIME()
)""")
    op.execute("CREATE SCHEMA audit_read")
    op.execute("CREATE VIEW audit_read.v_events AS SELECT * FROM audit.events")
    op.execute("""
CREATE VIEW semantic.v_open_incidents AS
SELECT i.incident_id, i.shipment_id, i.sensor_id, i.rule_id, i.rule_version, i.severity,
       i.opened_at, i.policy_unverified, s.status AS shipment_status, s.data_origin
FROM dbo.incidents AS i JOIN dbo.shipments AS s ON s.shipment_id = i.shipment_id
WHERE i.status = 'open'
""")

    for role in ("audit", "app", "auditor"):
        op.execute(f"CREATE ROLE polarops_{role}")
    op.execute("GRANT SELECT, INSERT ON dbo.rule_evaluations TO polarops_loader")
    op.execute("GRANT SELECT, INSERT, UPDATE ON dbo.incidents TO polarops_loader")
    op.execute("GRANT INSERT ON audit.events TO polarops_audit")
    op.execute("GRANT SELECT, INSERT ON dbo.approvals TO polarops_app")
    op.execute("GRANT UPDATE ON dbo.approvals (status, decided_at) TO polarops_app")
    op.execute("GRANT SELECT, INSERT ON dbo.actions TO polarops_app")
    op.execute("GRANT SELECT ON SCHEMA::audit_read TO polarops_auditor")
