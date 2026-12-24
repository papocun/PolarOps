"""The manifest of indexed documents, and the one view a reader may search.

Revision ID: 0005
"""

from alembic import op

revision = "0005"
down_revision = "0004"

TABLES = (
    """
CREATE TABLE dbo.documents (
    doc_id nvarchar(400) COLLATE Latin1_General_100_BIN2 NOT NULL PRIMARY KEY,
    source_path nvarchar(400) NOT NULL,
    deleted bit NOT NULL DEFAULT 0
)""",
    """
CREATE TABLE dbo.document_versions (
    version_id int IDENTITY PRIMARY KEY,
    doc_id nvarchar(400) COLLATE Latin1_General_100_BIN2 NOT NULL REFERENCES dbo.documents,
    revision int NOT NULL,
    content_hash char(64) NOT NULL,
    parser_version varchar(20) NOT NULL,
    format varchar(10) NOT NULL,
    title nvarchar(200) NOT NULL,
    declared_version nvarchar(40) NOT NULL,
    effective_from date NOT NULL,
    cargo_types nvarchar(max) NOT NULL,
    synthetic bit NOT NULL,
    blocks nvarchar(max) NOT NULL,
    state varchar(10) NOT NULL
        CHECK (state IN ('staged', 'current', 'replaced', 'withdrawn', 'abandoned')),
    UNIQUE (doc_id, revision)
)""",
    "CREATE UNIQUE INDEX one_staged ON dbo.document_versions (doc_id) WHERE state = 'staged'",
    "CREATE UNIQUE INDEX one_current ON dbo.document_versions (doc_id, effective_from) "
    "WHERE state = 'current'",
    """
CREATE TABLE dbo.chunks (
    chunk_id char(64) NOT NULL PRIMARY KEY,
    doc_id nvarchar(400) COLLATE Latin1_General_100_BIN2 NOT NULL REFERENCES dbo.documents,
    section nvarchar(max) NOT NULL,
    text nvarchar(max) NOT NULL
)""",
    """
CREATE TABLE dbo.embedding_profiles (
    profile_id int IDENTITY PRIMARY KEY,
    namespace varchar(40) NOT NULL UNIQUE,
    settings nvarchar(max) NOT NULL,
    is_live bit NOT NULL DEFAULT 0
)""",
    "CREATE UNIQUE INDEX one_live ON dbo.embedding_profiles (is_live) WHERE is_live = 1",
    """
CREATE TABLE dbo.profile_chunks (
    profile_id int NOT NULL REFERENCES dbo.embedding_profiles,
    chunk_id char(64) NOT NULL REFERENCES dbo.chunks,
    state varchar(10) NOT NULL CHECK (state IN ('upserting', 'visible', 'deleting')),
    PRIMARY KEY (profile_id, chunk_id)
)""",
    """
CREATE TABLE dbo.version_chunks (
    version_id int NOT NULL REFERENCES dbo.document_versions,
    profile_id int NOT NULL REFERENCES dbo.embedding_profiles,
    position int NOT NULL,
    chunk_id char(64) NOT NULL REFERENCES dbo.chunks,
    page int NULL,
    sheet nvarchar(100) NULL,
    row_from int NULL,
    row_to int NULL,
    PRIMARY KEY (version_id, profile_id, position)
)""",
    """
CREATE TABLE dbo.publications (
    version_id int NOT NULL REFERENCES dbo.document_versions,
    profile_id int NOT NULL REFERENCES dbo.embedding_profiles,
    verified_at datetime2(0) NOT NULL DEFAULT SYSUTCDATETIME(),
    PRIMARY KEY (version_id, profile_id)
)""",
)

VIEW = """
CREATE VIEW semantic.v_policy_chunks AS
SELECT p.namespace, c.chunk_id, v.doc_id, v.version_id, v.revision, v.title,
       v.declared_version, v.effective_from, v.cargo_types, v.synthetic, v.format,
       c.section, c.text, vc.position, vc.page, vc.sheet, vc.row_from, vc.row_to
FROM dbo.document_versions AS v
JOIN dbo.version_chunks AS vc ON vc.version_id = v.version_id
JOIN dbo.embedding_profiles AS p ON p.profile_id = vc.profile_id AND p.is_live = 1
JOIN dbo.chunks AS c ON c.chunk_id = vc.chunk_id
WHERE v.state = 'current'
"""


def upgrade() -> None:
    for statement in TABLES:
        op.execute(statement)
    op.execute(VIEW)
    for table in (
        "documents",
        "document_versions",
        "chunks",
        "embedding_profiles",
        "profile_chunks",
        "version_chunks",
        "publications",
    ):
        op.execute(f"GRANT SELECT, INSERT, UPDATE ON dbo.{table} TO polarops_loader")
    # Rows here mirror vectors, so they go when the vector does. History is kept elsewhere.
    op.execute("GRANT DELETE ON dbo.profile_chunks TO polarops_loader")
