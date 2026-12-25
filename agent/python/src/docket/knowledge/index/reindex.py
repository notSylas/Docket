"""`reindex` -- rebuild FTS5 and the LanceDB `chunks`/`pages` tables from
SQLite under the currently configured embedding model, then write the index
manifest (see `docket.knowledge.index.manifest`). Embedded and FTS-indexed chunk
text gets the file-name/heading context prefix (`docket.knowledge.index.context`);
this is how an index built before the prefix existed is upgraded.

What is indexed: the chunks of READY evidence versions whose source is ACTIVE
or MISSING -- what ingestion indexes (chunks are indexed before a version is
marked READY, and superseded versions' entries are removed). REVOKED,
TOMBSTONED, HARD_DELETE_PENDING and DELETED sources are left out: they can't
return to ACTIVE and retrieval never serves them. A MISSING source can come
back without re-ingestion, so it stays indexed. `pages` rows are re-embedded
from their stored `description` (no VLM calls) for the same set of versions;
rows of any other version are dropped.

Safety (LanceDB OSS has no `rename_table`): everything slow and fallible --
reading SQLite and embedding -- happens first, into scratch tables
`chunks__reindex`/`pages__reindex`, leaving the live index untouched. Only
then are the live tables swapped: each is replaced by one atomic
`create_table(mode="overwrite")` commit (LanceDB keeps the previous version),
then FTS5 is rewritten in a single SQLite transaction, and the manifest is
written LAST. If any swap step fails, the live LanceDB tables are restored
to their previous versions and the old manifest is put back. Before the first
swap a journal records the live versions and the manifest, and the manifest is
replaced by one no query accepts; a run that is killed between steps therefore
leaves an index that refuses to answer, and the next `docket reindex` first
restores what the journal records.

Memory: rows are read, embedded, staged and published in batches, so a rebuild
does not hold the library in memory.

Resumable: the scratch tables live in a separate LanceDB directory next to the
live one (`<lancedb>-reindex`), with a small checkpoint file beside it
(`<lancedb>-reindex.json`). After each embedded batch the checkpoint records
how many rows are staged and a digest of exactly what was embedded (model, row
keys and index texts). An interrupted run (Ctrl-C, crash, Ollama down) leaves
both in place; the next `docket reindex` re-verifies the staged prefix against
the current rows and continues after it instead of re-embedding from zero. A
changed model or any difference in the staged prefix discards the scratch and
starts clean. They are removed after a successful swap.
"""

from __future__ import annotations

import hashlib
import itertools
import json
import os
import shutil
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterator

import pyarrow as pa
from sqlalchemy import Engine, bindparam, text

from docket.core.writer_lock import WriterLock
from docket.core.db.models import SourceStatus, VersionStatus
from docket.knowledge.index.context import INDEX_TEXT_VERSION, index_text_for_chunk
from docket.knowledge.index.fts_index import ensure_fts_chunk_map_in
from docket.knowledge.index.manifest import new_manifest, read_manifest, write_manifest
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.inference.providers.gateway import InferenceGateway, embed_texts

_CHUNKS = "chunks"
_PAGES = "pages"
_STAGING_SUFFIX = "__reindex"

_ELIGIBLE_CHUNKS_SQL = text(
    "SELECT chunks.id, chunks.source_id, chunks.evidence_version_id, chunks.text, "
    "evidence_versions.file_path, evidence_units.locator_json, chunks.heading "
    "FROM chunks "
    "JOIN evidence_versions ON evidence_versions.id = chunks.evidence_version_id "
    "LEFT JOIN evidence_units ON evidence_units.id = chunks.evidence_unit_id "
    "JOIN sources ON sources.id = chunks.source_id "
    "WHERE evidence_versions.status = :ready AND sources.status IN :source_statuses "
    "AND chunks.id > :after ORDER BY chunks.id LIMIT :page"
).bindparams(bindparam("source_statuses", expanding=True))

_ELIGIBLE_VERSIONS_SQL = text(
    "SELECT evidence_versions.id FROM evidence_versions "
    "JOIN sources ON sources.id = evidence_versions.source_id "
    "WHERE evidence_versions.status = :ready AND sources.status IN :source_statuses"
).bindparams(bindparam("source_statuses", expanding=True))

_INDEXED_SOURCE_STATUSES = [SourceStatus.ACTIVE.name, SourceStatus.MISSING.name]
_PAGE_ROWS = 500  # rows held at a time while reading, staging and publishing
_UNPUBLISHED = "(index publication unfinished: run docket reindex)"


@dataclass(frozen=True)
class ReindexResult:
    chunks: int
    pages: int
    embed_model: str
    embed_dimension: int
    resumed_rows: int = 0  # rows taken from an interrupted run's scratch tables


def _open(db: Any, name: str):
    try:
        return db.open_table(name)
    except ValueError:  # lancedb has no dedicated "table not found" exception
        return None


class _Checkpoint:
    """Progress of the scratch tables, persisted atomically after every batch."""

    def __init__(self, path: Path, embed_model: str) -> None:
        self.path = path
        self.embed_model = embed_model
        self.tables: dict[str, dict] = {}
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if data.get("embed_model") == embed_model and isinstance(data.get("tables"), dict):
                self.tables = data["tables"]
        except (OSError, ValueError, AttributeError):
            pass

    def record(self, table: str, rows: int, digest: str) -> None:
        self.tables[table] = {"rows": rows, "digest": digest}
        tmp = self.path.with_name(self.path.name + ".tmp")
        tmp.write_text(json.dumps({"embed_model": self.embed_model, "tables": self.tables}), encoding="utf-8")
        with open(tmp, "rb") as handle:
            os.fsync(handle.fileno())
        os.replace(tmp, self.path)

    def clear(self) -> None:
        self.path.unlink(missing_ok=True)


def _row_digest(hasher: Any, key: tuple, index_text: str) -> None:
    hasher.update(json.dumps([list(key), index_text], ensure_ascii=False).encode("utf-8"))
    hasher.update(b"\n")


def _eligible(conn: Any, status: VersionStatus):
    """`(row, index text)` for every eligible chunk of `status`, a page at a time, in chunk id order."""
    after = ""
    while True:
        rows = conn.execute(
            _ELIGIBLE_CHUNKS_SQL,
            {"ready": status.name, "source_statuses": _INDEXED_SOURCE_STATUSES, "after": after, "page": _PAGE_ROWS},
        ).all()
        if not rows:
            return
        for r in rows:
            row = {"chunk_id": r[0], "source_id": r[1], "text": r[3], "evidence_version_id": r[2]}
            # What is embedded and FTS-indexed carries the context prefix (same function as ingestion); the stored
            # `text` columns stay verbatim.
            yield row, index_text_for_chunk(r[4], r[5], r[6], r[3])
        after = rows[-1][0]


def _scan(table: Any, columns: list[str] | None = None):
    """Record batches of a whole Lance table (never the table as one object)."""
    query = table.search()
    if columns:
        query = query.select(columns)
    return query.limit(max(table.count_rows(), 1)).to_batches(_PAGE_ROWS)


def _batched(pairs, size: int):
    batch = []
    for pair in pairs:
        batch.append(pair)
        if len(batch) == size:
            yield batch
            batch = []
    if batch:
        yield batch


def _build_staging(
    db: Any,
    name: str,
    pairs: Callable[[], Iterator[tuple[dict, str]]],
    gateway: InferenceGateway,
    batch_size: int,
    sleep: Callable[[float], None],
    *,
    key_columns: tuple[str, ...] = ("chunk_id",),
    checkpoint: _Checkpoint | None = None,
) -> tuple[int | None, int, int]:
    """Embed the `(row, text)` pairs batch by batch into a scratch table `name`.
    `pairs()` starts the same ordered sequence again each time it is called.
    Returns `(vector dimension or None if there was nothing to embed, rows,
    rows resumed from an earlier interrupted run)`.

    With a `checkpoint`, a scratch table left by an interrupted run is reused
    when its recorded prefix still matches the sequence exactly; otherwise it
    is dropped and the build starts from the first row."""
    hasher = hashlib.sha256()
    dimension: int | None = None
    staging = None
    start = 0
    source = pairs()
    saved = checkpoint.tables.get(name) if checkpoint is not None else None
    existing = _open(db, name)
    if existing is not None:
        usable = False
        if saved and saved["rows"] > 0 and existing.count_rows() == saved["rows"]:
            n = saved["rows"]
            prefix = hashlib.sha256()
            keys = []
            for row, index_text in itertools.islice(source, n):
                keys.append(tuple(row[c] for c in key_columns))
                _row_digest(prefix, keys[-1], index_text)
            if len(keys) == n and prefix.hexdigest() == saved["digest"]:
                staged = [tuple(r[c] for c in key_columns)
                          for batch in _scan(existing, list(key_columns)) for r in batch.to_pylist()]
                usable = staged == keys
                if usable:
                    staging, start = existing, n
                    dimension = existing.schema.field("vector").type.list_size
                    hasher = prefix
        if not usable:
            db.drop_table(name)
            source = pairs()
    end = start
    for batch in _batched(source, batch_size):
        vectors = embed_texts(gateway, [index_text for _, index_text in batch], batch_size=batch_size, sleep=sleep)
        if dimension is None:
            dimension = len(vectors[0])
        if any(len(v) != dimension for v in vectors):
            raise ValueError("embedding model returned vectors of differing dimensions")
        data = [{**row, "vector": vector} for (row, _), vector in zip(batch, vectors)]
        if staging is None:
            staging = db.create_table(name, data=data, mode="overwrite")
        else:
            staging.add(data)
        end += len(batch)
        for row, index_text in batch:
            _row_digest(hasher, tuple(row[c] for c in key_columns), index_text)
        if checkpoint is not None:
            checkpoint.record(name, end, hasher.copy().hexdigest())
    return dimension, end, start


def _journal_path(manifest_path: Path) -> Path:
    return manifest_path.with_name(manifest_path.name + ".publishing")


def recover_publication(db_path: str | Path, manifest_path: Path) -> bool:
    """Undo a publication that was interrupted between its steps. Caller holds the writer lock."""
    import lancedb

    journal = _journal_path(manifest_path)
    if not journal.exists():
        return False
    saved = json.loads(journal.read_text(encoding="utf-8"))
    db = lancedb.connect(str(db_path))
    for name, version in saved["tables"].items():
        table = _open(db, name)
        if table is None:
            continue
        if version is None:
            db.drop_table(name)
        else:
            table.restore(version)
    if saved["manifest"] is None:
        manifest_path.unlink(missing_ok=True)
    else:
        manifest_path.write_text(saved["manifest"], encoding="utf-8")
    journal.unlink()
    return True


def _start_publication(db: Any, manifest_path: Path, dimension: int) -> None:
    """Journal what is live, then make the index refuse queries until the new manifest is written."""
    live = {name: _open(db, name) for name in (_CHUNKS, _PAGES)}
    saved = {
        "tables": {name: None if table is None else table.version for name, table in live.items()},
        "manifest": manifest_path.read_text(encoding="utf-8") if manifest_path.exists() else None,
    }
    journal = _journal_path(manifest_path)
    tmp = journal.with_name(journal.name + ".tmp")
    with open(tmp, "w", encoding="utf-8") as handle:
        json.dump(saved, handle)
        handle.flush()
        os.fsync(handle.fileno())
    os.replace(tmp, journal)
    write_manifest(manifest_path, new_manifest(_UNPUBLISHED, dimension))


def reindex(
    *,
    engine: Engine,
    db_path: str | Path,
    gateway: InferenceGateway,
    manifest_path: Path,
    embed_model: str,
    batch_size: int = 32,
    sleep: Callable[[float], None] | None = None,
    embed_digest: str | None = None,
    tokenizer: str | None = None,
    writer_lock: WriterLock | None = None,
) -> ReindexResult:
    with (writer_lock or WriterLock(manifest_path.parent)).hold("rebuilding the search index"):
        return _reindex_unlocked(
            engine=engine, db_path=db_path, gateway=gateway, manifest_path=manifest_path,
            embed_model=embed_model, batch_size=batch_size, sleep=sleep, tokenizer=tokenizer,
            embed_digest=embed_digest,
        )


def _reindex_unlocked(
    *,
    engine: Engine,
    db_path: str | Path,
    gateway: InferenceGateway,
    manifest_path: Path,
    embed_model: str,
    batch_size: int = 32,
    sleep: Callable[[float], None] | None = None,
    embed_digest: str | None = None,
    tokenizer: str | None = None,
) -> ReindexResult:
    import lancedb

    sleep = sleep or time.sleep
    recover_publication(db_path, manifest_path)
    db = lancedb.connect(str(db_path))
    # Scratch tables live in their own directory so the live database never lists
    # them and an interrupted run can be resumed (see the module docstring).
    scratch_dir = Path(db_path).with_name(Path(db_path).name + _STAGING_SUFFIX.replace("__", "-"))
    checkpoint = _Checkpoint(scratch_dir.with_name(scratch_dir.name + ".json"), embed_model)
    chunks_staging, pages_staging = _CHUNKS + _STAGING_SUFFIX, _PAGES + _STAGING_SUFFIX
    scratch = lancedb.connect(str(scratch_dir))
    completed = False

    with engine.connect() as conn:
        version_ids = {
            row[0]
            for row in conn.execute(
                _ELIGIBLE_VERSIONS_SQL,
                {"ready": VersionStatus.READY.name, "source_statuses": _INDEXED_SOURCE_STATUSES},
            )
        }
    live_pages = _open(db, _PAGES)

    def chunk_pairs():
        with engine.connect() as conn:
            yield from _eligible(conn, VersionStatus.READY)

    def page_pairs():
        if live_pages is None:
            return
        columns = ["evidence_version_id", "source_id", "page_no", "description"]
        for batch in _scan(live_pages, columns):
            for row in batch.to_pylist():
                if row["evidence_version_id"] in version_ids:
                    yield row, row["description"]

    try:
        # Phase 1: build scratch tables. The live index is not touched.
        dimension, chunk_count, resumed_chunks = _build_staging(
            scratch, chunks_staging, chunk_pairs, gateway, batch_size, sleep, checkpoint=checkpoint,
        )
        page_dimension, page_count, resumed_pages = _build_staging(
            scratch, pages_staging, page_pairs, gateway, batch_size, sleep,
            key_columns=("evidence_version_id", "page_no"), checkpoint=checkpoint,
        )
        if dimension is None:
            dimension = page_dimension
        if dimension is None:
            # Nothing to embed: probe the model for its dimension.
            dimension = len(embed_texts(gateway, ["dimension probe"], sleep=sleep)[0])
        if page_dimension is not None and page_dimension != dimension:
            raise ValueError("embedding model returned vectors of differing dimensions")

        # Phase 2: swap. Each live table is replaced by one atomic commit; the journal restores whatever was already
        # swapped, at once if a later step fails and on the next run if the process is killed.
        previous = read_manifest(manifest_path)
        _start_publication(db, manifest_path, dimension)
        try:
            vector_type = pa.list_(pa.float32(), dimension)
            _swap(
                db,
                scratch,
                _CHUNKS,
                chunks_staging,
                pa.schema(
                    [
                        pa.field("chunk_id", pa.string()),
                        pa.field("source_id", pa.string()),
                        pa.field("text", pa.string()),
                        pa.field("evidence_version_id", pa.string()),
                        pa.field("vector", vector_type),
                    ]
                ),
                always=True,
            )
            _swap(
                db,
                scratch,
                _PAGES,
                pages_staging,
                pa.schema(
                    [
                        pa.field("evidence_version_id", pa.string()),
                        pa.field("source_id", pa.string()),
                        pa.field("page_no", pa.int64()),
                        pa.field("description", pa.string()),
                        pa.field("vector", vector_type),
                    ]
                ),
                always=live_pages is not None,
            )
            _rewrite_fts(engine)
            write_manifest(
                manifest_path,
                new_manifest(
                    embed_model,
                    dimension,
                    created_at=previous.created_at if previous else None,
                    tokenizer=tokenizer or (previous.tokenizer if previous else None),
                    embed_digest=embed_digest,
                ),
            )
            _journal_path(manifest_path).unlink()
            # The swapped-in table is a fresh flat one: rebuild the ANN index
            # when it is big enough. Best effort -- search is correct without it.
            try:
                LanceIndexWriter(db_path).maintain(manifest_path=manifest_path)
            except Exception:  # noqa: BLE001
                pass
            completed = True
        except BaseException:
            recover_publication(db_path, manifest_path)
            raise
    finally:
        if completed:
            checkpoint.clear()
            shutil.rmtree(scratch_dir, ignore_errors=True)

    return ReindexResult(
        chunks=chunk_count,
        pages=page_count,
        embed_model=embed_model,
        embed_dimension=dimension,
        resumed_rows=resumed_chunks + resumed_pages,
    )


def _swap(
    db: Any,
    scratch: Any,
    name: str,
    staging_name: str,
    empty_schema: pa.Schema,
    *,
    always: bool,
) -> None:
    """Replace live table `name` with the scratch table's rows (or an empty
    table when there are none). With `always` False and no scratch rows, the
    live table is left alone (it may not exist at all)."""
    staging = _open(scratch, staging_name)
    if staging is None and not always:
        return
    if staging is not None:
        db.create_table(name, data=_scan(staging), mode="overwrite")
    else:
        db.create_table(name, schema=empty_schema, mode="overwrite")


def _rewrite_fts(engine: Engine) -> None:
    """Replace the whole FTS5 table contents in one SQLite transaction, indexing
    the prefixed index text rather than the verbatim chunk text."""
    insert = text(
        "INSERT INTO fts_chunks (chunk_id, text, evidence_version_id, source_id) "
        "VALUES (:chunk_id, :text, :evidence_version_id, :source_id)"
    )
    with engine.begin() as conn:
        conn.execute(text("DELETE FROM fts_chunks"))
        # Tiered indexing: keyword-only (TEXT_READY) chunks have no vectors but keep their FTS rows through a rebuild.
        for status in (VersionStatus.READY, VersionStatus.TEXT_READY):
            for row, index_text in _eligible(conn, status):
                conn.execute(insert, {**row, "text": index_text})
        ensure_fts_chunk_map_in(conn)
