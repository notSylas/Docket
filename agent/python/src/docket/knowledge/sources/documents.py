"""Stable document identity and the read-only document listing.

A "document" is one `(source_id, file_path)` pair. Its id,
`document_id_for(source_id, file_path)`, is derived from that pair only, so it
is stable across content changes and new versions of the same file; it always
points at the document's CURRENT version (the latest non-SUPERSEDED
`EvidenceVersion`). A byte-identical copy in another source (or another path)
is a different document with a different id and is never a substitute.

`list_documents` backs the worker method `documents.list`; `current_documents`
and `available_version_ids` back the DOCUMENTS query scope
(`docket.intelligence.query.scope`). Everything here is read-only. No absolute
path, evidence-version id or chunk id ever leaves this module in a listing.
"""

from __future__ import annotations

import hashlib
import os
import re
from dataclasses import dataclass, replace
from datetime import timezone
from pathlib import PurePosixPath

from sqlalchemy import func, or_, select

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


def _scan(session, source_id: str | None, *, only_ids: set[str] | None = None, query_sql=None,
          with_reason: bool = False) -> dict[tuple[str, str], CurrentDocument]:
    """The current version of every document (optionally restricted by `query_sql`, an extra WHERE clause
    on the version/source columns, and by `only_ids`, a set of wanted document ids). Only light columns are read
    unless `with_reason` (failure text can be large)."""
    cols = [
        EvidenceVersion.id, EvidenceVersion.source_id, EvidenceVersion.file_path,
        EvidenceVersion.status, EvidenceVersion.observed_at, Source.path, Source.status,
    ]
    if with_reason:
        cols.append(EvidenceVersion.failure_reason)
    stmt = (
        select(*cols)
        .join(Source, Source.id == EvidenceVersion.source_id)
        .where(EvidenceVersion.status != VersionStatus.SUPERSEDED)
        .where(Source.status.not_in(_EXCLUDED_SOURCES))
    )
    if source_id is not None:
        stmt = stmt.where(EvidenceVersion.source_id == source_id)
    if query_sql is not None:
        stmt = stmt.where(query_sql)
    best: dict[tuple[str, str], CurrentDocument] = {}
    rank: dict[tuple[str, str], tuple] = {}
    for row in session.execute(stmt):
        vid, sid, fpath, vstatus, observed, spath, sstatus = row[:7]
        reason = row[7] if with_reason else None
        path = fpath or spath
        key = (sid, _normalize(path))
        order = (observed.isoformat() if observed is not None else "", vid)
        if key in rank and rank[key] >= order:
            continue
        rank[key] = order
        best[key] = CurrentDocument(
            document_id="", source_id=sid, path=path, version_id=vid,
            version_status=vstatus, source_status=sstatus, source_path=spath,
            observed_at=observed, failure_reason=reason,
        )
    # The id is only derived for the winners (one sha256 per document, not per version row).
    out: dict[tuple[str, str], CurrentDocument] = {}
    for key, d in best.items():
        doc_id = "doc_" + hashlib.sha256(f"{key[0]}\0{key[1]}".encode("utf-8")).hexdigest()[:32]
        if only_ids is not None and doc_id not in only_ids:
            continue
        out[key] = replace(d, document_id=doc_id)
    return out


def current_documents(session_factory, source_id: str | None = None) -> list[CurrentDocument]:
    """The current version of every document of every non-removed source
    (optionally one source). Documents that only have SUPERSEDED versions are
    omitted."""
    with session_factory() as session:
        return list(_scan(session, source_id, with_reason=True).values())


def available_version_ids(session_factory, document_ids) -> tuple[tuple[tuple[str, ...], ...], int]:
    """For the requested document ids: `(groups, available)` where `groups` has
    one tuple of eligible version ids per document in request order (an empty
    tuple when that document is unknown or has no eligible current version)
    and `available` counts the non-empty ones.

    Cost: O(number of non-superseded versions) light rows (no text columns) plus one sha256 per distinct
    document: a document id is a hash of (source, normalized path), so it cannot be inverted into a SQL
    predicate without a schema change (a stored id column). Measured in tests/unit/test_documents_list_search.py."""
    wanted = list(document_ids)
    with session_factory() as session:
        by_id = {d.document_id: d for d in _scan(session, None, only_ids=set(wanted)).values()}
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


_INTERNAL_ID = re.compile(r"\b(?:ev|eu|ch|chunk|rcp|src|auth|ws|doc|job|rec)_[A-Za-z0-9_]+", re.I)


def _safe_error(doc: CurrentDocument, name: str) -> str | None:
    if doc.version_status != VersionStatus.FAILED:
        return None
    from docket.documents.ingestion.importer import _FALLBACK_MESSAGE, failure_message  # plain-language + path scrub

    reason = doc.failure_reason or ""
    if "Traceback (most recent call last)" in reason or 'File "' in reason:
        return _FALLBACK_MESSAGE  # a raw stack trace is never user-facing and always carries paths
    text = failure_message(reason, name)
    text = _INTERNAL_ID.sub("", text)  # internal version/chunk/source ids are never shown
    text = re.sub(r"\s{2,}", " ", text).strip(" :;,-")
    return text[:300] or _FALLBACK_MESSAGE


MAX_QUERY = 200
MAX_IDS = 50


def _like_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _sort_key(d: CurrentDocument) -> tuple[str, str, str]:
    return (os.path.basename(d.path).casefold(), _relative_dir(d.path, d.source_path).casefold(), d.document_id)


def _record(d: CurrentDocument, names: dict[str, str], chunks: int) -> dict:
    name = os.path.basename(d.path)
    suffix = os.path.splitext(name)[1]
    return {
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
        "chunks": chunks,
    }


def _matches(d: CurrentDocument, needle: str, names: dict[str, str]) -> bool:
    name = os.path.basename(d.path)
    suffix = os.path.splitext(name)[1]
    fields = (name, _relative_dir(d.path, d.source_path), names.get(d.source_id, ""), suffix[1:] if suffix else "")
    return any(needle in f.casefold() for f in fields)


def _library_total(session, source_id: str | None) -> int:
    """Distinct (source, file) pairs with a non-superseded version, counted in SQL. (Paths are compared as stored,
    not normalised; for an unfiltered list the total is counted from the normalised keys instead.)"""
    inner = (
        select(EvidenceVersion.source_id, func.coalesce(EvidenceVersion.file_path, Source.path))
        .join(Source, Source.id == EvidenceVersion.source_id)
        .where(EvidenceVersion.status != VersionStatus.SUPERSEDED)
        .where(Source.status.not_in(_EXCLUDED_SOURCES))
    )
    if source_id is not None:
        inner = inner.where(EvidenceVersion.source_id == source_id)
    return int(session.execute(select(func.count()).select_from(inner.distinct().subquery())).scalar() or 0)


def list_documents(
    session_factory, *, source_id: str | None = None, limit: int = DEFAULT_LIMIT, offset: int = 0,
    query: str | None = None, ids=None,
) -> dict:
    """The `documents.list` result:
    `{"documents": [...], "total": n, "library_total": m, "has_more": bool}`.

    `total` counts the documents matching `query` (all of them when it is empty); `library_total` counts every
    document of `source_id` (or of all sources) ignoring `query`. With `ids`, exactly those documents are returned
    (unknown ones omitted, request order, duplicates collapsed; `query`, `limit` and `offset` are ignored) and
    `has_more` is false. Order is (name, folder, id) casefolded, so pages never overlap or skip."""
    from docket.knowledge.sources.resolve import display_names

    needle = (query or "").strip().casefold()
    with session_factory() as session:
        sources = [s for s in session.query(Source).all() if s.status != SourceStatus.DELETED]
        names = display_names(sources)
        if ids is not None:
            wanted = list(dict.fromkeys(ids))
            found = {d.document_id: d for d in _scan(session, source_id, only_ids=set(wanted)).values()}
            docs = [found[i] for i in wanted if i in found]
            library_total = _library_total(session, source_id)
            page, total, has_more = docs, len(docs), False
        else:
            clause = None
            if needle:
                conds = []
                if needle.isascii():
                    pattern = "%" + _like_escape(needle) + "%"
                    conds += [EvidenceVersion.file_path.like(pattern, escape="\\"),
                              EvidenceVersion.file_path.is_(None),
                              EvidenceVersion.file_path.op("GLOB")("*[^ -~]*")]  # non-ASCII may case-fold into a match
                    hit_sources = [sid for sid, n in names.items() if needle in n.casefold()]
                    if hit_sources:
                        conds.append(EvidenceVersion.source_id.in_(hit_sources))
                    clause = or_(*conds)
            docs = [d for d in _scan(session, source_id, query_sql=clause).values()
                    if not needle or _matches(d, needle, names)]
            docs.sort(key=_sort_key)
            total = len(docs)
            library_total = _library_total(session, source_id) if needle else total
            page = docs[offset: offset + limit]
            has_more = offset + len(page) < total
        counts: dict[str, int] = {}
        reasons: dict[str, str | None] = {}
        if page:
            vids = [d.version_id for d in page]
            counts = dict(session.execute(
                select(Chunk.evidence_version_id, func.count()).where(Chunk.evidence_version_id.in_(vids))
                .group_by(Chunk.evidence_version_id)
            ).all())
            failed = [d.version_id for d in page if d.version_status == VersionStatus.FAILED]
            if failed:
                reasons = dict(session.execute(
                    select(EvidenceVersion.id, EvidenceVersion.failure_reason).where(EvidenceVersion.id.in_(failed))
                ).all())
    out = [_record(replace(d, failure_reason=reasons.get(d.version_id)), names, int(counts.get(d.version_id, 0)))
           for d in page]
    return {"documents": out, "total": total, "library_total": library_total, "has_more": has_more}
