"""The loader may resolve a quarantine entry but not rewrite what was quarantined.

Revision ID: 0004
"""

from alembic import op

revision = "0004"
down_revision = "0003"


def upgrade() -> None:
    op.execute("REVOKE UPDATE ON dbo.quarantine FROM polarops_loader")
    op.execute(
        "GRANT UPDATE ON dbo.quarantine (resolution, resolved_at, previous_payload, previous_hash) "
        "TO polarops_loader"
    )
