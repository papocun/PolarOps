"""Staged publication: record, upsert, verify, then flip in one transaction.

A failure anywhere leaves what is served untouched, and running again finishes the job.
"""

from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path
from time import sleep

from sqlalchemy import Engine, text
from sqlalchemy.exc import SQLAlchemyError

from polarops.documents import Document, DocumentError, parse_folder
from polarops.index.chunking import ChunkSettings, chunk, chunk_blocks
from polarops.index.manifest import Manifest, Version
from polarops.index.ports import Embedder, VectorStore
from polarops.index.profile import METRIC, VECTOR_TYPE
from polarops.index.profile import profile as profile_of

MAX_DOC_ID = 400
FETCH_ATTEMPTS = 6  # with a doubling pause from half a second: about 16 seconds


class IndexRefused(Exception):
    """The sync did not run, or stopped. Nothing that was being served has changed."""


@dataclass
class SyncReport:
    published: list[str] = field(default_factory=list)
    pending: list[str] = field(default_factory=list)  # staged, not yet visible in the store
    withdrawn: list[str] = field(default_factory=list)
    unchanged: int = 0
    embedded: int = 0
    upserted: int = 0
    removed: int = 0
    errors: list[DocumentError] = field(default_factory=list)


class Indexer:
    def __init__(
        self,
        engine: Engine,
        store: VectorStore,
        embedder: Embedder,
        chunks: ChunkSettings | None = None,
        *,
        batch_size: int = 50,
        pause: Callable[[float], None] = sleep,
    ) -> None:
        self._engine = engine
        self._store = store
        self._embedder = embedder
        self._chunks = chunks = chunks or ChunkSettings()
        self._batch_size = batch_size
        self._pause = pause
        self._settings, self.namespace = profile_of(embedder, store, self._chunks)

    def live_namespace(self) -> str | None:
        with self._engine.connect() as connection:
            return Manifest(connection).live_namespace()

    @contextmanager
    def _locked(self) -> Iterator[Manifest]:
        """One sync at a time. The session owns the lock, so losing the connection ends both."""
        try:
            connection = self._engine.connect().execution_options(isolation_level="AUTOCOMMIT")
            with connection:
                result = connection.execute(
                    text(
                        "SET NOCOUNT ON; DECLARE @result int; "
                        "EXEC @result = sp_getapplock @Resource = 'polarops_sync', "
                        "@LockMode = 'Exclusive', @LockOwner = 'Session', @LockTimeout = 0, "
                        "@DbPrincipal = 'polarops_loader'; SELECT @result"
                    )
                ).scalar_one()
                connection.exec_driver_sql("SET NOCOUNT OFF")
                if result < 0:
                    raise IndexRefused("another sync is running")
                try:
                    yield Manifest(connection)
                finally:
                    try:
                        connection.exec_driver_sql(
                            "EXEC sp_releaseapplock @Resource = 'polarops_sync', "
                            "@LockOwner = 'Session', @DbPrincipal = 'polarops_loader'"
                        )
                    except SQLAlchemyError:
                        connection.invalidate()  # closing the session releases the lock
        except SQLAlchemyError as error:
            # Only the type: a driver message can quote document text.
            cause = getattr(error, "orig", None) or error
            raise IndexRefused(f"database error: {type(cause).__name__}") from None

    def _check_index(self) -> None:
        info = self._store.describe()
        if info is None:
            raise IndexRefused(f"index {self._store.index_name!r} does not exist")
        found = (info.dimension, info.metric, info.vector_type)
        wanted = (self._embedder.dimension, METRIC, VECTOR_TYPE)
        if found != wanted:
            raise IndexRefused(f"index is {found}, the profile needs {wanted}")

    def sync(self, folder: Path, *, allow_mass_delete: bool = False) -> SyncReport:
        self._check_index()
        if not folder.is_dir():
            raise IndexRefused(f"no such folder: {folder.name}")
        with self._locked() as manifest:
            # Read inside the lock, so an older reading can never overwrite a newer one.
            documents, errors = parse_folder(folder)
            if any(error.source_path == "." for error in errors):
                raise IndexRefused(f"the folder cannot be listed: {folder.name}")
            report = SyncReport(errors=errors)
            for document in [d for d in documents if len(d.doc_id) > MAX_DOC_ID]:
                documents.remove(document)
                errors.append(DocumentError("path_too_long", document.source_path))
            profile = manifest.profile(self.namespace, self._settings)
            live = manifest.live_namespace()
            if live is None:
                manifest.make_live(profile)
            elif live != self.namespace:
                raise IndexRefused("this embedding profile is not live; build it first")
            gone = self._gone(manifest.known(), documents, errors)
            if len(gone) * 2 > len(manifest.known()) and not allow_mass_delete:
                raise IndexRefused(
                    f"mass deletion: {len(gone)} of {len(manifest.known())} documents are missing"
                )
            with manifest.transaction():
                for doc_id in gone:
                    manifest.withdraw(doc_id)
                known = manifest.known()
                restoring: list[tuple[Document, list[Version]]] = []
                for document in documents:
                    versions = [] if document.doc_id in known else manifest.restorable(document)
                    if versions:
                        for version in versions:
                            self._place(manifest, profile, version)
                        restoring.append((document, versions))
                    elif not self._stage(manifest, profile, document):
                        report.unchanged += 1
                # A staged version whose file no longer parses must not replace a good one.
                failed = {e.source_path.lower() for e in errors}
                for version in manifest.versions("staged"):
                    if version.doc_id in failed:
                        manifest.abandon(version.version_id)
                    else:
                        self._place(manifest, profile, version)
            report.withdrawn = gone
            waiting = [v.version_id for _, versions in restoring for v in versions]
            self._fill(manifest, profile, report, waiting)
            for document, versions in restoring:
                if all(manifest.version_is_visible(v.version_id, profile) for v in versions):
                    manifest.restore(versions, document)
                    report.published.append(document.doc_id)
                    waiting = [i for i in waiting if i not in {v.version_id for v in versions}]
                else:
                    report.pending.append(document.doc_id)
            for version in manifest.versions("staged"):
                if manifest.version_is_visible(version.version_id, profile):
                    manifest.publish(version, profile)
                    report.published.append(version.doc_id)
                else:
                    report.pending.append(version.doc_id)
            # A vector that was lost and cannot be seen again leaves its document short.
            for version in manifest.versions("current"):
                if not manifest.version_is_visible(version.version_id, profile):
                    report.pending.append(version.doc_id)
            report.published.sort()
            report.pending = sorted(set(report.pending))
            self._sweep(manifest, profile, report, waiting)
        return report

    def build_profile(self) -> SyncReport:
        """Index every current version under this profile, then make it the live one."""
        self._check_index()
        report = SyncReport()
        with self._locked() as manifest:
            profile = manifest.profile(self.namespace, self._settings)
            current = manifest.versions("current")
            with manifest.transaction():
                for version in current:
                    self._place(manifest, profile, version)
            self._fill(manifest, profile, report)
            missing = [
                v.doc_id for v in current if not manifest.version_is_visible(v.version_id, profile)
            ]
            if missing:
                report.pending = missing
                return report
            with manifest.transaction():
                for version in current:
                    manifest.record_publication(version.version_id, profile)
            manifest.make_live(profile)
            self._sweep(manifest, profile, report)
        return report

    @staticmethod
    def _gone(
        known: dict[str, str], documents: list[Document], errors: list[DocumentError]
    ) -> list[str]:
        """Documents whose file is no longer there. A file that only failed to parse stays."""
        present = {d.doc_id for d in documents}
        failed = [e.source_path.lower() for e in errors]
        return sorted(
            doc_id
            for doc_id in known
            if doc_id not in present
            and not any(doc_id == path or doc_id.startswith(f"{path}/") for path in failed)
        )

    def _place(self, manifest: Manifest, profile: int, version: Version) -> None:
        """Chunk a stored version under this profile, if that has not been done."""
        blocks = manifest.blocks(version.version_id)
        manifest.add_chunks(version, profile, chunk_blocks(version.doc_id, blocks, self._chunks))

    def _stage(self, manifest: Manifest, profile: int, document: Document) -> bool:
        """False if the document is already published as it is."""
        staged = manifest.versions("staged", document.doc_id)
        current = manifest.versions("current", document.doc_id)
        # Compare with the newest revision only, so going back to older text is a change.
        newest = max(current, key=lambda v: v.version_id, default=None)
        if staged and staged[0].matches(document):
            version = staged[0]
        else:
            for stale in staged:
                manifest.abandon(stale.version_id)
            if newest and newest.matches(document):
                return False
            version = manifest.add_version(document)
        manifest.add_chunks(version, profile, chunk(document, self._chunks))
        return True

    def _fill(
        self,
        manifest: Manifest,
        profile: int,
        report: SyncReport,
        restoring: list[int] | None = None,
    ) -> None:
        """Upsert the vectors this profile lacks, then wait until the store shows them."""
        # The store, not the manifest, says what it holds: a namespace can be emptied.
        believed = manifest.visible_ids(profile)
        # An empty namespace may not exist yet, so do not ask about it.
        lost = believed - self._store.list_ids(self.namespace) if believed else set()
        manifest.mark(profile, sorted(lost), "upserting")
        wanted = manifest.not_visible(profile, restoring or [])
        # An interrupted run may have got these in; do not pay for them twice.
        arrived = self._visible([w.chunk_id for w in wanted if w.state == "upserting"])
        manifest.mark(profile, sorted(arrived), "visible")
        wanted = [w for w in wanted if w.chunk_id not in arrived]
        for start in range(0, len(wanted), self._batch_size):
            batch = wanted[start : start + self._batch_size]
            vectors = self._embedder.embed([item.text for item in batch])
            report.embedded += len(batch)
            # The intent is recorded first, so a crash cannot leave an untracked vector.
            manifest.mark(profile, [w.chunk_id for w in batch], "upserting")
            self._store.upsert(
                self.namespace,
                [
                    # Only facts that never change for a chunk; versions and dates stay in SQL.
                    (w.chunk_id, v, {"doc_id": w.doc_id, "format": w.format})
                    for w, v in zip(batch, vectors, strict=True)
                ],
            )
            report.upserted += len(batch)
        missing = [w.chunk_id for w in wanted]
        delay = 0.5
        for attempt in range(FETCH_ATTEMPTS):
            found = self._visible(missing)
            manifest.mark(profile, sorted(found), "visible")
            missing = [key for key in missing if key not in found]
            if not missing:
                return
            if attempt < FETCH_ATTEMPTS - 1:
                self._pause(delay)
                delay *= 2

    def _visible(self, ids: list[str]) -> set[str]:
        found: set[str] = set()
        for start in range(0, len(ids), self._batch_size):
            found |= self._store.fetch(self.namespace, ids[start : start + self._batch_size])
        return found

    def _sweep(
        self,
        manifest: Manifest,
        profile: int,
        report: SyncReport,
        restoring: list[int] | None = None,
    ) -> None:
        unused = manifest.unused(profile, restoring or [])
        for start in range(0, len(unused), self._batch_size):
            batch = unused[start : start + self._batch_size]
            manifest.mark(profile, batch, "deleting")
            self._store.delete(self.namespace, batch)
            manifest.forget(profile, batch)
            report.removed += len(batch)
