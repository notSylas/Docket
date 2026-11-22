"""Stable document identity and the read-only document listing.

A "document" is one `(source_id, file_path)` pair. Its id,
`document_id_for(source_id, file_path)`, is derived from that pair only, so it
is stable across content changes and new versions of the same file; it always
points at the document's CURRENT version (the latest non-SUPERSEDED
`EvidenceVersion`). A byte-identical copy in another source (or another path)
is a different document with a different id and is never a substitute.

`list_documents` backs the worker method `documents.list`; `current_documents`
and `available_version_ids` back the DOCUMENTS query scope
(`docket.services.query.scope`). Everything here is read-only. No absolute
path, evidence-version id or chunk id ever leaves this module in a listing.
"""

from __future__ import annotations

import hashlib
import os
from dataclasses import dataclass
from datetime import timezone
from pathlib import PurePosixPath

from sqlalchemy import func, select

from docket.core.db.models import Chunk, EvidenceVersion, Source, SourceStatus, VersionStatus

_EXCLUDED_SOURCES = (SourceStatus.DELETED, SourceStatus.TOMBSTONED, SourceStatus.HARD_DELETE_PENDING)
_SERVABLE = (VersionStatus.READY, VersionStatus.TEXT_READY)
MAX_LIMIT = 500
DEFAULT_LIMIT = 200


def _normalize(file_path: str) -> str:
    return os.path.normpath(str(file_path))


def document_id_for(source_id: str, file_path: str) -> str:
    """`doc_` + the first 32 hex chars of sha256 over the source id and the
    normalized file path (NUL separated)."""
    digest = hashlib.sha256(f"{source_id}\0{_normalize(file_path)}".encode("utf-8")).hexdigest()
    return "doc_" + digest[:32]


@dataclass(frozen=True)
class CurrentDocument:
    document_id: str
    source_id: str
    path: str  # internal only: never serialised
    version_id: str  # internal only: never serialised
    version_status: VersionStatus
    source_status: SourceStatus
    source_path: str  # internal only
    observed_at: object
    failure_reason: str | None

    @property
    def available(self) -> bool:
        """The same eligibility as `signals.load_eligible_versions`."""
        return self.source_status == SourceStatus.ACTIVE and self.version_status in _SERVABLE


def current_documents(session_factory, source_id: str | None = None) -> list[CurrentDocument]:
    """The current version of every document of every non-removed source
    (optionally one source). Documents that only have SUPERSEDED versions are
    omitted."""
    stmt = (
        select(
            EvidenceVersion.id, EvidenceVersion.source_id, EvidenceVersion.file_path,
            EvidenceVersion.status, EvidenceVersion.observed_at, EvidenceVersion.failure_reason,
            Source.path, Source.status,
        )
        .join(Source, Source.id == EvidenceVersion.source_id)
        .where(EvidenceVersion.status != VersionStatus.SUPERSEDED)
        .where(Source.status.not_in(_EXCLUDED_SOURCES))
    )
    if source_id is not None:
        stmt = stmt.where(EvidenceVersion.source_id == source_id)
    best: dict[tuple[str, str], CurrentDocument] = {}
    rank: dict[tuple[str, str], tuple] = {}
    with session_factory() as session:
        for vid, sid, fpath, vstatus, observed, reason, spath, sstatus in session.execute(stmt):
            path = fpath or spath
            key = (sid, _normalize(path))
            order = (observed.isoformat() if observed is not None else "", vid)
            if key in rank and rank[key] >= order:
                continue
            rank[key] = order
            best[key] = CurrentDocument(
                document_id=document_id_for(sid, path), source_id=sid, path=path, version_id=vid,
                version_status=vstatus, source_status=sstatus, source_path=spath,
                observed_at=observed, failure_reason=reason,
            )
    return list(best.values())


def available_version_ids(session_factory, document_ids) -> tuple[tuple[tuple[str, ...], ...], int]:
    """For the requested document ids: `(groups, available)` where `groups` has
    one tuple of eligible version ids per document in request order (an empty
    tuple when that document is unknown or has no eligible current version)
    and `available` counts the non-empty ones."""
    wanted = list(document_ids)
    by_id = {d.document_id: d for d in current_documents(session_factory)}
    groups = []
    for doc_id in wanted:
        doc = by_id.get(doc_id)
        groups.append((doc.version_id,) if doc is not None and doc.available else ())
    return tuple(groups), sum(1 for g in groups if g)


def _status(doc: CurrentDocument) -> str:
    if doc.source_status != SourceStatus.ACTIVE or doc.version_status == VersionStatus.SUPERSEDED:
        return "unavailable"
    if doc.version_status in _SERVABLE:
        return "ready"
    if doc.version_status == VersionStatus.PENDING:
        return "processing"
    return "failed"


def _relative_dir(path: str, source_path: str) -> str:
    try:
        rel = os.path.relpath(os.path.dirname(_normalize(path)), _normalize(source_path))
    except ValueError:
        return ""
    if rel in (".", "") or rel == ".." or rel.startswith(".." + os.sep) or os.path.isabs(rel):
        return ""
    return PurePosixPath(*rel.split(os.sep)).as_posix()


def _iso(value) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).isoformat().replace("+00:00", "Z")


def _safe_error(doc: CurrentDocument, name: str) -> str | None:
    if doc.version_status != VersionStatus.FAILED:
        return None
    from docket.services.ingestion.importer import failure_message  # condense + plain-language + path scrub

    return failure_message(doc.failure_reason, name)


def list_documents(
    session_factory, *, source_id: str | None = None, limit: int = DEFAULT_LIMIT, offset: int = 0
) -> dict:
    """The `documents.list` result: `{"documents": [...], "total": n, "has_more": bool}`."""
    from docket.services.sources.resolve import display_names

    with session_factory() as session:
        sources = [s for s in session.query(Source).all() if s.status != SourceStatus.DELETED]
    names = display_names(sources)
    docs = current_documents(session_factory, source_id)
    docs.sort(key=lambda d: (os.path.basename(d.path).lower(), _relative_dir(d.path, d.source_path).lower(),
                             d.document_id))
    total = len(docs)
    page = docs[offset: offset + limit]
    counts: dict[str, int] = {}
    if page:
        with session_factory() as session:
            ids = [d.version_id for d in page]
            counts = dict(
                session.execute(
                    select(Chunk.evidence_version_id, func.count())
                    .where(Chunk.evidence_version_id.in_(ids))
                    .group_by(Chunk.evidence_version_id)
                ).all()
            )
    out = []
    for d in page:
        name = os.path.basename(d.path)
        suffix = os.path.splitext(name)[1]
        out.append({
            "document_id": d.document_id,
            "name": name,
            "file_type": suffix[1:].lower() if suffix else "",
            "relative_dir": _relative_dir(d.path, d.source_path),
            "source_id": d.source_id,
            "source_name": names.get(d.source_id, ""),
            "source_status": d.source_status.value,
            "status": _status(d),
            "version_status": d.version_status.value,
            "indexed_at": _iso(d.observed_at),
            "error": _safe_error(d, name),
            "chunks": int(counts.get(d.version_id, 0)),
        })
    return {"documents": out, "total": total, "has_more": offset + len(page) < total}
