"""Remove ONE document from Docket (the user's "remove this from my library").

Removing a document from Docket is not deleting the user's file:

* a file in a folder the user connected is left exactly where it is, and the source's ignore list gets its relative path so
  a later scan does not bring it back;
* a file that was imported is a copy Docket made in its managed folder; that copy is deleted. The file the user imported
  from is never opened or touched.

Order matters, because the process can die at any point:

1. a journal entry is written (0600, under ``<data_dir>/removals``);
2. ONE transaction moves every version of the document to SUPERSEDED, which is what retrieval, listing and citation reading
   filter on, so from here on the document cannot be used as evidence;
3. index entries, rows, structured records, blobs and the managed copy are deleted;
4. the journal entry is removed.

`resume_removals` re-runs any journal entry that is still there (every step is idempotent). The worker calls it at start and
before answering a question. Free database pages and old vector-table versions are compacted away, but this is not a
forensic erase: it makes no promise about what the filesystem or the disk itself still holds.
"""
from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from pathlib import Path

from sqlalchemy import select, text

from docket.core import platform as osx
from docket.core.db.models import Chunk, EvidenceVersion, Source, VersionStatus
from docket.core.writer_lock import lock_for_sessions
from docket.knowledge.evidence.references import count_blob_references, delete_blob_references_for
from docket.knowledge.evidence.structure_store import delete_structures
from docket.documents.ingestion.ignore import IgnoreRulesError, dump_rules_json, parse_rules_json
from docket.knowledge.sources.documents import document_id_for

logger = logging.getLogger(__name__)

JOURNAL_DIRNAME = "removals"


@dataclass(frozen=True)
class RemovalResult:
    outcome: str  # "removed" | "not_found"
    name: str = ""
    source_id: str = ""
    version_ids: list[str] = field(default_factory=list)
    original_kept: bool = True  # False only when the deleted copy was Docket's own managed copy


def _journal_dir(context) -> Path:
    return Path(context.settings.data_dir) / JOURNAL_DIRNAME


def pending_removals(context) -> list[Path]:
    folder = _journal_dir(context)
    return sorted(folder.glob("doc_*.json")) if folder.is_dir() else []


def _write_journal(path: Path, entry: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    tmp = path.with_suffix(f".{os.getpid()}.tmp")
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | osx.BINARY, 0o600)
    with os.fdopen(fd, "w") as handle:
        json.dump(entry, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, path)


def _find(session, document_id: str) -> tuple[str, str] | None:
    """(source_id, file path) of a document. Every version counts, including superseded ones: old content of a file the
    user removes must go too."""
    rows = session.execute(
        select(EvidenceVersion.source_id, EvidenceVersion.file_path, Source.path)
        .join(Source, Source.id == EvidenceVersion.source_id)
        .distinct()
    )
    for source_id, file_path, source_path in rows:
        path = file_path or source_path
        if document_id_for(source_id, path) == document_id:
            return source_id, path
    return None


def _versions(session, source_id: str, path: str) -> list[EvidenceVersion]:
    wanted = os.path.normpath(path)
    source_path = session.get(Source, source_id).path
    return [
        v for v in session.execute(select(EvidenceVersion).where(EvidenceVersion.source_id == source_id)).scalars()
        if os.path.normpath(v.file_path or source_path) == wanted
    ]


def _managed_folder(context) -> str:
    from docket.documents.ingestion.importer import MANAGED_DIRNAME

    return os.path.realpath(Path(context.settings.data_dir) / MANAGED_DIRNAME)


def remove_document(context, document_id: str) -> RemovalResult:
    with lock_for_sessions(context.session_factory).hold("removing a document"):
        journal = _journal_dir(context) / f"{document_id}.json"
        if journal.is_file():
            return _carry_out(context, journal)
        if not _looks_like_id(document_id):
            return RemovalResult("not_found")
        with context.session_factory() as session:
            found = _find(session, document_id)
            if found is None:
                return RemovalResult("not_found")
            source_id, path = found
            source = session.get(Source, source_id)
            managed = os.path.realpath(source.path) == _managed_folder(context)
        _write_journal(journal, {"source_id": source_id, "path": path, "managed": managed, "hashes": [], "version_ids": []})
        return _carry_out(context, journal)


def resume_removals(context) -> int:
    """Finish every interrupted removal. Raises when one cannot be finished."""
    pending = pending_removals(context)
    if not pending:
        return 0
    with lock_for_sessions(context.session_factory).hold("finishing a document removal"):
        for journal in pending_removals(context):
            _carry_out(context, journal)
    return len(pending)


def _looks_like_id(value: str) -> bool:
    return value.startswith("doc_") and len(value) == 36 and all(c in "0123456789abcdef" for c in value[4:])


def _carry_out(context, journal: Path) -> RemovalResult:
    from docket.operations.feedback import FeedbackStore

    entry = json.loads(journal.read_text())
    source_id, path, managed = entry["source_id"], entry["path"], entry["managed"]
    name = os.path.basename(path)

    # Step 2: one transaction after which nothing serves this document.
    with context.session_factory() as session:
        source = session.get(Source, source_id)
        versions = _versions(session, source_id, path) if source is not None else []
        for version in versions:
            version.status = VersionStatus.SUPERSEDED
        if source is not None and not managed:
            relative = os.path.relpath(path, source.path)
            if relative != "." and not relative.startswith(".."):
                try:
                    rules = parse_rules_json(source.rules_json, strict=True)
                except IgnoreRulesError:  # leave them as they are: indexing is stopped until they are fixed
                    rules = None
                if rules is not None and Path(relative).as_posix() not in rules["ignored_files"]:
                    rules["ignored_files"].append(Path(relative).as_posix())
                    source.rules_json = dump_rules_json(rules)
        session.execute(text("DELETE FROM ingest_queue WHERE source_id = :s AND file_path = :p"), {"s": source_id, "p": path})
        session.commit()
        version_ids = sorted(set(entry["version_ids"]) | {v.id for v in versions})
        chunk_ids = set(entry.get("chunk_ids", []))
        if version_ids:
            chunk_ids.update(session.execute(select(Chunk.id).where(Chunk.evidence_version_id.in_(version_ids))).scalars())
        hashes = set(entry["hashes"])
        for version in versions:
            hashes.add(version.content_hash)
            if version.page_images_json:
                hashes.update(json.loads(version.page_images_json).values())
    entry |= {"version_ids": version_ids, "hashes": sorted(hashes), "chunk_ids": sorted(chunk_ids)}
    _write_journal(journal, entry)  # so a later attempt still knows what to destroy once the rows are gone

    # Step 3: indexes (FTS, vectors, page images), then rows, then bytes.
    for version_id in version_ids:
        context.index_manager.delete_version(version_id)
    delete_structures(context.store, version_ids)
    FeedbackStore(context.settings.data_dir).purge(version_ids, chunk_ids)
    from docket.knowledge.documents.builder import delete_for_version
    from docket.knowledge.documents.kag import gc_orphan_entities

    for version_id in version_ids:
        delete_for_version(context.session_factory, version_id)
    with context.session_factory() as session:
        session.execute(text("PRAGMA secure_delete=ON"))
        for version_id in version_ids:
            delete_blob_references_for(session, referencing_table="evidence_versions", referencing_id=version_id)
            session.execute(text("DELETE FROM chunk_aliases WHERE evidence_version_id = :v"), {"v": version_id})
            row = session.get(EvidenceVersion, version_id)
            if row is not None:
                session.delete(row)  # cascades to its units and chunks
        session.flush()
        gc_orphan_entities(session)
        unreferenced = [h for h in hashes if count_blob_references(session, h) == 0]
        session.commit()
    for content_hash in unreferenced:
        context.store.destroy(content_hash)
    if managed:
        _delete_managed_copy(_managed_folder(context), path)
    _compact(context)
    journal.unlink(missing_ok=True)
    return RemovalResult("removed", name, source_id, version_ids, original_kept=not managed)


def _delete_managed_copy(folder: str, path: str) -> None:
    """Delete Docket's own copy, and only that: a plain file directly inside the managed folder."""
    if os.path.realpath(os.path.dirname(path)) != folder:
        logger.warning("removal: a managed document is not inside the managed folder; no file deleted")
        return
    try:
        os.unlink(path)  # a symlink is removed itself, never its target
    except FileNotFoundError:
        pass


def _compact(context) -> None:
    """Best effort: drop deleted text from free pages, the full-text index and old vector-table versions."""
    from datetime import timedelta

    for writer in ("vector_writer", "visual_index_writer"):
        try:
            table = getattr(context, writer).table
            if table is not None:
                table.optimize(cleanup_older_than=timedelta(0), delete_unverified=True)
        except Exception as exc:  # noqa: BLE001 -- the rows are already deleted; compaction can happen later
            logger.warning("removal: vector compaction failed (%s)", type(exc).__name__)
    for statement in ("INSERT INTO fts_chunks(fts_chunks) VALUES('optimize')",
                      "INSERT INTO fts_documents(fts_documents) VALUES('optimize')", "VACUUM", "PRAGMA wal_checkpoint(TRUNCATE)"):
        try:
            with context.engine.connect().execution_options(isolation_level="AUTOCOMMIT") as conn:
                conn.execute(text(statement))
        except Exception as exc:  # noqa: BLE001
            logger.warning("removal: database compaction failed (%s)", type(exc).__name__)
