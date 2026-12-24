"""An orphan whose key was stored with other content is `superseded`, not `loaded`.

Revision ID: 0003
"""

from alembic import op

revision = "0003"
down_revision = "0002"


def upgrade() -> None:
    # 0001 left the check unnamed, so find it by its column.
    op.execute("""
DECLARE @name sysname = (
    SELECT cc.name FROM sys.check_constraints AS cc
    JOIN sys.columns AS c
      ON c.object_id = cc.parent_object_id AND c.column_id = cc.parent_column_id
    WHERE cc.parent_object_id = OBJECT_ID('dbo.quarantine') AND c.name = 'resolution'
);
DECLARE @sql nvarchar(400) = N'ALTER TABLE dbo.quarantine DROP CONSTRAINT ' + QUOTENAME(@name);
EXEC (@sql);
""")
    op.execute(
        "ALTER TABLE dbo.quarantine ADD CONSTRAINT ck_quarantine_resolution "
        "CHECK (resolution IN ('dismissed', 'replaced', 'loaded', 'superseded'))"
    )
