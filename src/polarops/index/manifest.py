"""The SQL side of publication. Every call runs on the connection that holds the lock."""

import json
from collections.abc import Iterable, Iterator, Sequence
from contextlib import contextmanager, suppress
from dataclasses import asdict, dataclass
from datetime import date

from sqlalchemy import Connection, bindparam, text
from sqlalchemy.exc import SQLAlchemyError

from polarops.documents import Block, Document
from polarops.index.chunking import Chunk, embedded_text

ALWAYS = date(1900, 1, 1)  # a document with no effective date


@dataclass(frozen=True)
class Wanted:
    """A vector that should be in the store and is not known to be."""

    chunk_id: str
    doc_id: str
    format: str
    text: str
    state: str


@dataclass(frozen=True)
class Version:
    version_id: int
    doc_id: str
    content_hash: str
    parser_version: str
    state: str
    effective_from: date

    def matches(self, document: Document) -> bool:
        return (self.content_hash, self.parser_version) == (
            document.content_hash,
            document.parser_version,
        )


class Manifest:
    def __init__(self, connection: Connection) -> None:
        self._connection = connection

    @contextmanager
    def transaction(self) -> Iterator[None]:
        # The connection is in autocommit mode, so the session lock never pins a transaction.
        self._connection.exec_driver_sql("BEGIN TRANSACTION")
        try:
            yield
        except BaseException:
            # A dead connection has already rolled back; keep the original error.
            with suppress(SQLAlchemyError):
                self._connection.exec_driver_sql("IF @@TRANCOUNT > 0 ROLLBACK TRANSACTION")
            raise
        self._connection.exec_driver_sql("COMMIT TRANSACTION")

    def _execute(self, statement: str, /, **values: object):  # type: ignore[no-untyped-def]
        return self._connection.execute(text(statement), values)

    def _wanted(self, restoring: Sequence[int], statement: str, /, **values: object):  # type: ignore[no-untyped-def]
        query = text(statement).bindparams(bindparam("restoring", expanding=True))
        return self._connection.execute(query, {**values, "restoring": list(restoring)})

    # Profiles

    def profile(self, namespace: str, settings: str) -> int:
        self._execute(
            "IF NOT EXISTS (SELECT 1 FROM embedding_profiles WHERE namespace = :namespace) "
            "INSERT INTO embedding_profiles (namespace, settings) VALUES (:namespace, :settings)",
            namespace=namespace,
            settings=settings,
        )
        return int(
            self._execute(
                "SELECT profile_id FROM embedding_profiles WHERE namespace = :namespace",
                namespace=namespace,
            ).scalar_one()
        )

    def live_namespace(self) -> str | None:
        value = self._execute(
            "SELECT namespace FROM embedding_profiles WHERE is_live = 1"
        ).scalar_one_or_none()
        return None if value is None else str(value)

    def make_live(self, profile: int) -> None:
        with self.transaction():
            self._execute("UPDATE embedding_profiles SET is_live = 0 WHERE is_live = 1")
            self._execute(
                "UPDATE embedding_profiles SET is_live = 1 WHERE profile_id = :profile",
                profile=profile,
            )

    # Versions

    def known(self) -> dict[str, str]:
        """doc_id to source path, for every document not withdrawn."""
        rows = self._execute("SELECT doc_id, source_path FROM documents WHERE deleted = 0")
        return {row.doc_id: row.source_path for row in rows}

    def versions(self, state: str, doc_id: str | None = None) -> list[Version]:
        """Oldest revision first."""
        rows = self._execute(
            "SELECT version_id, doc_id, content_hash, parser_version, state, effective_from "
            "FROM document_versions WHERE state = :state "
            "AND (:doc_id IS NULL OR doc_id = :doc_id) ORDER BY doc_id, revision",
            state=state,
            doc_id=doc_id,
        )
        return [Version(**row._mapping) for row in rows]

    def add_version(self, document: Document) -> Version:
        self._execute(
            "IF EXISTS (SELECT 1 FROM documents WHERE doc_id = :id) "
            "UPDATE documents SET source_path = :path, deleted = 0 WHERE doc_id = :id "
            "ELSE INSERT INTO documents (doc_id, source_path) VALUES (:id, :path)",
            id=document.doc_id,
            path=document.source_path,
        )
        effective = document.effective_from or ALWAYS
        version_id = self._execute(
            "INSERT INTO document_versions (doc_id, revision, content_hash, parser_version, "
            "format, title, declared_version, effective_from, cargo_types, synthetic, blocks, "
            "state) OUTPUT inserted.version_id SELECT :id, COALESCE(MAX(revision), 0) + 1, "
            ":hash, :parser, :format, :title, :declared, :effective, :cargo, :synthetic, "
            ":blocks, 'staged' FROM document_versions WHERE doc_id = :id",
            id=document.doc_id,
            hash=document.content_hash,
            parser=document.parser_version,
            format=document.format,
            title=document.title[:200],
            declared=document.version,
            effective=effective,
            cargo=json.dumps(document.cargo_types),
            synthetic=document.synthetic,
            blocks=json.dumps([asdict(block) for block in document.blocks]),
        ).scalar_one()
        return Version(
            int(version_id),
            document.doc_id,
            document.content_hash,
            document.parser_version,
            "staged",
            effective,
        )

    def blocks(self, version: int) -> list[Block]:
        stored = self._execute(
            "SELECT blocks FROM document_versions WHERE version_id = :version", version=version
        ).scalar_one()
        return [Block(**{**b, "section": tuple(b["section"])}) for b in json.loads(stored)]

    def add_chunks(self, version: Version, profile: int, chunks: Iterable[Chunk]) -> None:
        """Record where each chunk sits in this version under this profile, once."""
        if self._execute(
            "SELECT TOP (1) 1 FROM version_chunks "
            "WHERE version_id = :version AND profile_id = :profile",
            version=version.version_id,
            profile=profile,
        ).first():
            return
        for position, item in enumerate(chunks):
            self._execute(
                "IF NOT EXISTS (SELECT 1 FROM chunks WHERE chunk_id = :chunk) "
                "INSERT INTO chunks (chunk_id, doc_id, section, text) "
                "VALUES (:chunk, :id, :section, :body)",
                chunk=item.chunk_id,
                id=version.doc_id,
                section=json.dumps(item.section, ensure_ascii=False),
                body=item.text,
            )
            self._execute(
                "INSERT INTO version_chunks (version_id, profile_id, position, chunk_id, page, "
                "sheet, row_from, row_to) "
                "VALUES (:version, :profile, :position, :chunk, :page, :sheet, :row, :end)",
                version=version.version_id,
                profile=profile,
                position=position,
                chunk=item.chunk_id,
                page=item.page,
                sheet=item.sheet,
                row=item.row,
                end=item.end_row,
            )

    def abandon(self, version: int) -> None:
        self._execute(
            "UPDATE document_versions SET state = 'abandoned' WHERE version_id = :version",
            version=version,
        )

    def withdraw(self, doc_id: str) -> None:
        # Only what was in force is remembered as withdrawn, so a restore brings back that.
        self._execute(
            "UPDATE document_versions SET state = CASE state WHEN 'current' THEN 'withdrawn' "
            "ELSE 'abandoned' END WHERE doc_id = :id AND state IN ('current', 'staged')",
            id=doc_id,
        )
        self._execute("UPDATE documents SET deleted = 1 WHERE doc_id = :id", id=doc_id)

    def restorable(self, document: Document) -> list[Version]:
        """The versions a returning, unchanged file brings back.

        They stay withdrawn until their vectors are visible. If the file returns changed,
        the withdrawn versions are history.
        """
        withdrawn = self.versions("withdrawn", document.doc_id)
        newest = max(withdrawn, key=lambda v: v.version_id, default=None)
        if newest is not None and newest.matches(document):
            return withdrawn
        self._execute(
            "UPDATE document_versions SET state = 'replaced' "
            "WHERE doc_id = :id AND state = 'withdrawn'",
            id=document.doc_id,
        )
        return []

    def restore(self, versions: list[Version], document: Document) -> None:
        with self.transaction():
            for version in versions:
                self._execute(
                    "UPDATE document_versions SET state = 'current' WHERE version_id = :version",
                    version=version.version_id,
                )
            self._execute(
                "UPDATE documents SET deleted = 0, source_path = :path WHERE doc_id = :id",
                id=document.doc_id,
                path=document.source_path,
            )

    def visible_ids(self, profile: int) -> set[str]:
        rows = self._execute(
            "SELECT chunk_id FROM profile_chunks WHERE profile_id = :profile AND state = 'visible'",
            profile=profile,
        )
        return {row.chunk_id for row in rows}

    def record_publication(self, version: int, profile: int) -> None:
        self._execute(
            "IF NOT EXISTS (SELECT 1 FROM publications "
            "WHERE version_id = :version AND profile_id = :profile) "
            "INSERT INTO publications (version_id, profile_id) VALUES (:version, :profile)",
            version=version,
            profile=profile,
        )

    def publish(self, version: Version, profile: int) -> None:
        with self.transaction():
            self.record_publication(version.version_id, profile)
            self._execute(
                "UPDATE document_versions SET state = 'replaced' WHERE doc_id = :id "
                "AND effective_from >= :effective AND state = 'current'",
                id=version.doc_id,
                effective=version.effective_from,
            )
            self._execute(
                "UPDATE document_versions SET state = 'current' WHERE version_id = :version",
                version=version.version_id,
            )

    # Vectors

    def not_visible(self, profile: int, restoring: Sequence[int] = ()) -> list[Wanted]:
        """Wanted vectors not known to be held."""
        rows = self._wanted(
            restoring,
            "SELECT DISTINCT c.chunk_id, c.doc_id, v.format, c.section, c.text, p.state "
            "FROM version_chunks vc "
            "JOIN document_versions v ON v.version_id = vc.version_id "
            "JOIN chunks c ON c.chunk_id = vc.chunk_id "
            "LEFT JOIN profile_chunks p ON p.profile_id = vc.profile_id "
            "AND p.chunk_id = vc.chunk_id "
            "WHERE vc.profile_id = :profile "
            "AND (v.state IN ('current', 'staged') OR v.version_id IN :restoring) "
            "AND (p.state IS NULL OR p.state <> 'visible') ORDER BY c.chunk_id",
            profile=profile,
        )
        return [
            Wanted(
                row.chunk_id,
                row.doc_id,
                row.format,
                embedded_text(json.loads(row.section), row.text),
                row.state or "",
            )
            for row in rows
        ]

    def mark(self, profile: int, chunk_ids: Iterable[str], state: str) -> None:
        with self.transaction():
            for chunk_id in chunk_ids:
                self._execute(
                    "UPDATE profile_chunks SET state = :state "
                    "WHERE profile_id = :profile AND chunk_id = :chunk; "
                    "IF NOT EXISTS (SELECT 1 FROM profile_chunks "
                    "WHERE profile_id = :profile AND chunk_id = :chunk) "
                    "INSERT INTO profile_chunks (profile_id, chunk_id, state) "
                    "VALUES (:profile, :chunk, :state)",
                    profile=profile,
                    chunk=chunk_id,
                    state=state,
                )

    def version_is_visible(self, version: int, profile: int) -> bool:
        placed = self._execute(
            "SELECT TOP (1) 1 FROM version_chunks "
            "WHERE version_id = :version AND profile_id = :profile",
            version=version,
            profile=profile,
        ).first()
        return (
            placed is not None
            and not self._execute(
                "SELECT TOP (1) 1 FROM version_chunks vc LEFT JOIN profile_chunks p "
                "ON p.profile_id = vc.profile_id AND p.chunk_id = vc.chunk_id "
                "WHERE vc.version_id = :version AND vc.profile_id = :profile "
                "AND (p.state IS NULL OR p.state <> 'visible')",
                version=version,
                profile=profile,
            ).first()
        )

    def unused(self, profile: int, restoring: Sequence[int] = ()) -> list[str]:
        rows = self._wanted(
            restoring,
            "SELECT chunk_id FROM profile_chunks p WHERE profile_id = :profile AND NOT EXISTS ("
            "SELECT 1 FROM version_chunks vc JOIN document_versions v "
            "ON v.version_id = vc.version_id WHERE vc.profile_id = p.profile_id "
            "AND vc.chunk_id = p.chunk_id "
            "AND (v.state IN ('current', 'staged') OR v.version_id IN :restoring))",
            profile=profile,
        )
        return [row.chunk_id for row in rows]

    def forget(self, profile: int, chunk_ids: Iterable[str]) -> None:
        with self.transaction():
            for chunk_id in chunk_ids:
                self._execute(
                    "DELETE FROM profile_chunks WHERE profile_id = :profile AND chunk_id = :chunk",
                    profile=profile,
                    chunk=chunk_id,
                )
