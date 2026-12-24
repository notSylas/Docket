"""SQLAlchemy 2.0 ORM models for the Docket "Evidence Core" schema.

This is a deliberately trimmed-down subset of the full DB design doc:
workspaces, authorized sources, sources, evidence versions/units, chunk
recipes, chunks, and ingestion jobs. Trust/sensitivity/multi-user tables are
out of scope for this checkpoint.
"""

from __future__ import annotations

import enum
import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    Enum,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from docket.core.db.identity import compute_chunk_id, compute_recipe_id

__all__ = [
    "Base",
    "SourceStatus",
    "VersionStatus",
    "IngestionJobStatus",
    "Workspace",
    "AuthorizedSource",
    "Source",
    "EvidenceVersion",
    "EvidenceUnit",
    "EvidenceBlobReference",
    "ChunkRecipe",
    "Chunk",
    "IngestionJob",
    "IngestionFileResult",
    "IngestQueueItem",
    "ChunkAlias",
    "ConnectorAccount",
    "compute_recipe_id",
    "compute_chunk_id",
]


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Base(DeclarativeBase):
    pass


class SourceStatus(str, enum.Enum):
    ACTIVE = "active"
    MISSING = "missing"
    REVOKED = "revoked"
    TOMBSTONED = "tombstoned"
    HARD_DELETE_PENDING = "hard_delete_pending"
    DELETED = "deleted"


class VersionStatus(str, enum.Enum):
    """Lifecycle of one `EvidenceVersion` row -- replaces the old
    `is_current: bool` column (see Upgrade doc 03 section 4).

    PENDING -> READY | FAILED, with SUPERSEDED reachable directly from any
    of the three (supersession always wins immediately, regardless of where
    a row was in its own lifecycle -- see `EvidenceManager.mark_version_status`).

    Tiered indexing adds TEXT_READY between PENDING and READY:
    PENDING -> TEXT_READY -> READY (or PENDING -> READY directly when a file
    has no fast text path or is ingested in one pass). TEXT_READY versions
    own *provisional* chunks that are in SQLite + FTS only (no embeddings, no
    vector rows); they are eligible for the keyword (FTS) leg and for file
    name lookup but never for the vector leg. Upgrading to READY replaces the
    provisional chunks in one transaction. SUPERSEDED is reachable from it.

    - PENDING: bytes stored, not yet processed. Set at insert, in the same
      transaction as the blob write (`EvidenceManager.ingest_file`).
    - READY: parsing, chunking, and indexing all succeeded; this version's
      chunks are servable.
    - FAILED: processing raised; no chunks are servable. Distinct from a
      document that legitimately parses to zero chunks (READY with no
      chunks, not FAILED).
    - SUPERSEDED: newer content has been stored for the same
      (source_id, file_path).
    """

    PENDING = "pending"
    READY = "ready"
    FAILED = "failed"
    SUPERSEDED = "superseded"
    TEXT_READY = "text_ready"


# Statuses whose chunks the keyword (FTS) leg, the resolver, file-name lookup
# and query scopes may serve. The vector/visual legs stay READY-only.
KEYWORD_SERVABLE = (VersionStatus.READY, VersionStatus.TEXT_READY)


class IngestionJobStatus(str, enum.Enum):
    PENDING = "pending"
    RUNNING = "running"
    SUCCEEDED = "succeeded"
    FAILED = "failed"
    PARTIAL = "partial"


def _new_id(prefix: str) -> str:
    return f"{prefix}_{uuid.uuid4().hex}"


class Workspace(Base):
    __tablename__ = "workspaces"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: _new_id("ws"))
    name: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, nullable=False)

    authorized_sources: Mapped[list["AuthorizedSource"]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )
    sources: Mapped[list["Source"]] = relationship(
        back_populates="workspace", cascade="all, delete-orphan"
    )


class AuthorizedSource(Base):
    __tablename__ = "authorized_sources"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: _new_id("auth"))
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id"), nullable=False, index=True
    )
    scope_path: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, nullable=False)

    workspace: Mapped["Workspace"] = relationship(back_populates="authorized_sources")
    sources: Mapped[list["Source"]] = relationship(back_populates="authorized_source")


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: _new_id("src"))
    workspace_id: Mapped[str] = mapped_column(
        ForeignKey("workspaces.id"), nullable=False, index=True
    )
    authorized_source_id: Mapped[str] = mapped_column(
        ForeignKey("authorized_sources.id"), nullable=False, index=True
    )
    source_type: Mapped[str] = mapped_column(String, nullable=False)
    path: Mapped[str] = mapped_column(String, nullable=False)
    status: Mapped[SourceStatus] = mapped_column(
        Enum(SourceStatus, name="source_status"),
        nullable=False,
        default=SourceStatus.ACTIVE,
    )
    # Orthogonal to `status` -- a paused source is still ACTIVE and
    # servable on its last-synced content; only background refresh is
    # suspended. Deliberately NOT a `SourceStatus` value (Upgrade doc 03
    # section 6: forcing "paused" into the lifecycle enum would need an
    # awkward "paused-but-still-active" state). `None` means not paused.
    sync_paused_at: Mapped[datetime | None] = mapped_column(nullable=True)
    # Set to `now + <configured retention window>` on entry to TOMBSTONED
    # (`SourceManager.mark_tombstoned`); `SourceManager.sweep_expired_retentions`
    # advances any source whose deadline has passed to HARD_DELETE_PENDING.
    # `None` outside of TOMBSTONED. See Upgrade doc 03 section 6.
    retention_deadline: Mapped[datetime | None] = mapped_column(nullable=True)
    # Free-text reason recorded alongside a status transition -- e.g.
    # distinguishing a user-initiated disconnect from a connector-detected
    # access-loss REVOKED (Upgrade doc 03 section 6's explicit decision to
    # reuse REVOKED for both rather than add a new enum value per cause), or
    # the tombstone reason left behind once a purge completes (DELETED).
    # Overwritten on each transition that supplies one; `None` if a
    # transition never provided one. Deliberately NOT a DB enum: the set of
    # reasons is expected to grow as real connectors are built.
    status_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    # Optional user-facing name; None means "derive it from the folder name"
    # (`knowledge/sources/resolve.py`).
    display_name: Mapped[str | None] = mapped_column(String, nullable=True)
    # JSON text: {"version": 1, "exclude": [gitignore-style patterns],
    # "include": [...], "ignored_files": [relative paths]}. Per-source
    # discovery rules layered over the built-in ignore rules and
    # `.docketignore` (`documents/ingestion/ignore.py`). None = no rules.
    rules_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(
        default=_utcnow, onupdate=_utcnow, nullable=False
    )

    workspace: Mapped["Workspace"] = relationship(back_populates="sources")
    authorized_source: Mapped["AuthorizedSource"] = relationship(back_populates="sources")
    evidence_versions: Mapped[list["EvidenceVersion"]] = relationship(
        back_populates="source", cascade="all, delete-orphan"
    )
    ingestion_jobs: Mapped[list["IngestionJob"]] = relationship(
        back_populates="source", cascade="all, delete-orphan"
    )
    chunks: Mapped[list["Chunk"]] = relationship(
        back_populates="source", cascade="all, delete-orphan"
    )


class EvidenceVersion(Base):
    __tablename__ = "evidence_versions"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: _new_id("ev"))
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False, index=True)
    # Which file within the source this version is for -- nullable for
    # backward compatibility with pre-CP8 rows/tests that only ever tracked
    # one file per source (see migration 0002's docstring for why this
    # exists: without it, "current version" can't be scoped per file for a
    # multi-file "local_folder" source).
    file_path: Mapped[str | None] = mapped_column(String, nullable=True)
    content_hash: Mapped[str] = mapped_column(String, nullable=False, index=True)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False)
    mime_type: Mapped[str | None] = mapped_column(String, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(nullable=False, default=_utcnow)
    parser_name: Mapped[str] = mapped_column(String, nullable=False)
    parser_version: Mapped[str] = mapped_column(String, nullable=False)
    formula_regions_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # JSON-encoded {page_no: content_hash} mapping into the same
    # ContentAddressedStore used for document bytes -- one entry per page
    # whose rendered image Docling produced (visual retrieval checkpoint 2).
    # Nullable, same posture as `formula_regions_json`: populated on
    # ingest/backfill, never retroactively for rows written before this
    # column existed unless that source is re-ingested.
    page_images_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    # JSON-encoded list of {item_ref, page_no, transcription, model} --
    # unverified VLM transcriptions of individual formula regions (Phase B
    # checkpoint 1 of "verified formula transcription"), traceable back to
    # the exact source region in `formula_regions_json` via `item_ref`/
    # `page_no`. Never overwrites or replaces `formula_regions_json` -- that
    # column's existing schema is read by other code. Nullable, same posture
    # as `page_images_json`: populated only when
    # `settings.formula_transcription_enabled` is True, never retroactively
    # for rows written before this column existed unless that source is
    # re-ingested. These transcriptions are NOT searchable/citable evidence
    # -- see docs/architecture/accuracy-evaluation.md's "Formula evidence and
    # experiments" section; promoting them requires a separate, later,
    # manually verified decision this checkpoint does not make.
    formula_transcriptions_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    status: Mapped[VersionStatus] = mapped_column(
        Enum(VersionStatus, name="version_status"),
        nullable=False,
        default=VersionStatus.PENDING,
    )
    # Short plain-language reason, set when the version becomes FAILED.
    failure_reason: Mapped[str | None] = mapped_column(String, nullable=True)
    # The file's mtime (epoch seconds) when this version was ingested.
    source_mtime: Mapped[float | None] = mapped_column(Float, nullable=True)

    source: Mapped["Source"] = relationship(back_populates="evidence_versions")
    evidence_units: Mapped[list["EvidenceUnit"]] = relationship(
        back_populates="evidence_version", cascade="all, delete-orphan"
    )
    chunks: Mapped[list["Chunk"]] = relationship(
        back_populates="evidence_version", cascade="all, delete-orphan"
    )
    # Document-layer record (one per version; see docket.knowledge.documents).
    # The cascade makes purge/delete paths remove it with the version.
    document: Mapped["Document | None"] = relationship(
        back_populates="evidence_version", cascade="all, delete-orphan", uselist=False
    )


class EvidenceUnit(Base):
    __tablename__ = "evidence_units"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: _new_id("eu"))
    evidence_version_id: Mapped[str] = mapped_column(
        ForeignKey("evidence_versions.id"), nullable=False, index=True
    )
    unit_index: Mapped[int] = mapped_column(Integer, nullable=False)
    heading: Mapped[str | None] = mapped_column(String, nullable=True)
    content_hash: Mapped[str] = mapped_column(String, nullable=False)
    # Short, open-ended string identifying what kind of structural element
    # this unit represents -- 'section' (default) for the only kind that
    # exists today (a Docling markdown-heading section). Future adapters
    # will introduce values like 'cell', 'range', 'slide', 'message' --
    # deliberately a plain string, NOT a DB enum, since this set is expected
    # to grow with each new adapter (see Upgrade doc 03 section 7's closing
    # paragraph: design the locator shape per-adapter as each is built, not
    # all up front). Contrast with `VersionStatus`, a real DB enum, whose
    # value set is fixed and won't grow.
    unit_kind: Mapped[str] = mapped_column(String, nullable=False, default="section")
    # JSON-encoded, kind-specific structured location, e.g.
    # {"sheet": "Revenue", "cell": "B14"} for a future 'cell' kind, or
    # {"slide": 3, "shape_id": 7} for 'slide'. NULL for the existing
    # 'section' kind -- a markdown heading section doesn't have this kind of
    # structured locator; `heading` already serves as its human-readable
    # label. Same storage convention as `formula_regions_json`/
    # `page_images_json` above: a plain Text column, application code does
    # json.dumps/json.loads, not a native JSON column type.
    locator_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    evidence_version: Mapped["EvidenceVersion"] = relationship(back_populates="evidence_units")
    chunks: Mapped[list["Chunk"]] = relationship(back_populates="evidence_unit")


class EvidenceBlobReference(Base):
    """One row per live reference from some other row into the
    `ContentAddressedStore`, keyed by `content_hash` -- Upgrade doc 03
    section 8. Written in the SAME transaction as any code path that writes
    a hash into the store (`EvidenceManager.ingest_file` for primary bytes,
    `VisualIndexer.save_page_images` for each page-image hash inside
    `EvidenceVersion.page_images_json`), so refcounts can never drift from
    what's actually stored.

    `COUNT` rows for a given `content_hash` to decide whether a blob is safe
    to move to `trash/` during a source purge -- a blob is eligible for
    removal only when it has zero rows here. Two different `EvidenceVersion`
    rows (from the same source re-ingesting reverted content, or from two
    different sources with identical bytes) can each hold their own
    reference row to the same `content_hash`; deleting one must not remove
    the blob while the other still references it.

    Deliberately NOT a real foreign key to `evidence_versions.id`:
    `referencing_table`/`referencing_id` are plain strings so this table can
    hold references from a future referencing table (e.g. a later adapter
    that writes hashes somewhere else) without a schema change.
    """

    __tablename__ = "evidence_blob_references"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: _new_id("ebr"))
    content_hash: Mapped[str] = mapped_column(String, nullable=False, index=True)
    referencing_table: Mapped[str] = mapped_column(String, nullable=False)
    referencing_id: Mapped[str] = mapped_column(String, nullable=False)
    # What this particular reference is *of* -- 'content' for
    # `EvidenceVersion.content_hash`, `'page_image:<page_no>'` for one entry
    # of `EvidenceVersion.page_images_json`. Plain string, not a DB enum:
    # expected to grow as new hash-bearing columns/adapters appear.
    role: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, nullable=False)

    __table_args__ = (
        Index(
            "ix_evidence_blob_references_referencing",
            "referencing_table",
            "referencing_id",
        ),
        UniqueConstraint(
            "content_hash",
            "referencing_table",
            "referencing_id",
            "role",
            name="uq_evidence_blob_references_tuple",
        ),
    )


class ChunkRecipe(Base):
    """A chunking configuration. ``id`` is the content-derived recipe id
    (see :func:`docket.core.db.identity.compute_recipe_id`); there is no separate
    surrogate key.
    """

    __tablename__ = "chunk_recipes"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    chunk_size: Mapped[int] = mapped_column(Integer, nullable=False)
    overlap: Mapped[int] = mapped_column(Integer, nullable=False)
    splitter: Mapped[str] = mapped_column(String, nullable=False)
    parser_name: Mapped[str] = mapped_column(String, nullable=False)
    parser_version: Mapped[str] = mapped_column(String, nullable=False)
    created_at: Mapped[datetime] = mapped_column(default=_utcnow, nullable=False)

    chunks: Mapped[list["Chunk"]] = relationship(back_populates="chunk_recipe")


class Chunk(Base):
    """A single chunk of text. ``id`` is the content-derived chunk id (see
    :func:`docket.core.db.identity.compute_chunk_id`); there is no separate
    surrogate key. Re-ingesting identical content with the same recipe
    produces the same id, so the primary key doubles as the dedup guard.
    """

    __tablename__ = "chunks"

    id: Mapped[str] = mapped_column(String, primary_key=True)
    source_id: Mapped[str] = mapped_column(
        ForeignKey("sources.id"), nullable=False, index=True
    )
    evidence_version_id: Mapped[str] = mapped_column(
        ForeignKey("evidence_versions.id"), nullable=False, index=True
    )
    evidence_unit_id: Mapped[str] = mapped_column(
        ForeignKey("evidence_units.id"), nullable=False, index=True
    )
    chunk_recipe_id: Mapped[str] = mapped_column(
        ForeignKey("chunk_recipes.id"), nullable=False, index=True
    )
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    heading: Mapped[str | None] = mapped_column(String, nullable=True)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    content_hash: Mapped[str] = mapped_column(String, nullable=False, index=True)
    # 1-indexed page numbers this chunk spans (inclusive), per-chunk because
    # a chunk's sliding window can cross a page boundary that its owning
    # EvidenceUnit doesn't. Nullable: existing rows (ingested before this
    # column existed) and any chunk for which no page marker was ever
    # matched stay NULL rather than guessing -- see
    # docket.documents.parsing.chunker's module docstring.
    page_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    page_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # Distinguishes a literal extracted value from a Docket-computed
    # derivation (`derived`) from a generated interpretation such as a
    # visual description or formula transcription (`generated`). Lives on
    # `Chunk`, not `EvidenceUnit`, because `Chunk` is what retrieval actually
    # filters and serves -- see Upgrade doc 03 section 7 and
    # `docket.knowledge.retrieval.hybrid`, where `Chunk` rows are the thing
    # returned to the caller. Plain string, NOT a DB enum: `extracted`/
    # `derived`/`generated` are today's three values but are conceptual
    # categories that may need refinement later (contrast `VersionStatus`,
    # whose value set is fixed). Every chunk today is produced only from
    # parsed document text (see `docket.documents.parsing.chunker`), so
    # `extracted` is the correct default for all existing and new rows until
    # a `derived`/`generated` producer actually exists.
    provenance: Mapped[str] = mapped_column(String, nullable=False, default="extracted")
    # True for Tier-1 chunks (fast text path; SQLite + FTS only, replaced when
    # the version is upgraded to READY). See `VersionStatus.TEXT_READY`.
    provisional: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="0"
    )

    source: Mapped["Source"] = relationship(back_populates="chunks")
    evidence_version: Mapped["EvidenceVersion"] = relationship(back_populates="chunks")
    evidence_unit: Mapped["EvidenceUnit"] = relationship(back_populates="chunks")
    chunk_recipe: Mapped["ChunkRecipe"] = relationship(back_populates="chunks")

    __table_args__ = (
        Index("ix_chunks_source_id_content_hash", "source_id", "content_hash"),
    )


class IngestionJob(Base):
    __tablename__ = "ingestion_jobs"

    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: _new_id("job"))
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False, index=True)
    status: Mapped[IngestionJobStatus] = mapped_column(
        Enum(IngestionJobStatus, name="ingestion_job_status"),
        nullable=False,
        default=IngestionJobStatus.PENDING,
    )
    started_at: Mapped[datetime] = mapped_column(default=_utcnow, nullable=False)
    finished_at: Mapped[datetime | None] = mapped_column(nullable=True)
    error: Mapped[str | None] = mapped_column(Text, nullable=True)
    stats_json: Mapped[str | None] = mapped_column(Text, nullable=True)

    source: Mapped["Source"] = relationship(back_populates="ingestion_jobs")


class IngestionFileResult(Base):
    """Durable outcomes, independent of evidence creation and later retries."""

    __tablename__ = "ingestion_file_results"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: _new_id("file"))
    job_id: Mapped[str] = mapped_column(ForeignKey("ingestion_jobs.id", ondelete="CASCADE"), nullable=False, index=True)
    path: Mapped[str] = mapped_column(Text, nullable=False)
    outcome: Mapped[str] = mapped_column(String, nullable=False, default="pending")
    chunks_written: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failure_reason: Mapped[str | None] = mapped_column(Text, nullable=True)
    started_at: Mapped[datetime | None] = mapped_column(nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(nullable=True)
    __table_args__ = (UniqueConstraint("job_id", "path", name="uq_ingestion_file_job_path"),)


class ConnectorAccount(Base):
    """A read-only remote mail account. Holds no secret: credentials live in
    the environment (or a future OS keyring), referenced by `credential_ref`."""

    __tablename__ = "connector_accounts"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: _new_id("con"))
    provider: Mapped[str] = mapped_column(String, nullable=False)
    account_label: Mapped[str] = mapped_column(String, nullable=False)
    source_id: Mapped[str | None] = mapped_column(ForeignKey("sources.id"), nullable=True, index=True)
    config_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    cursor_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    credential_ref: Mapped[str | None] = mapped_column(String, nullable=True)
    last_sync_at: Mapped[datetime | None] = mapped_column(nullable=True)
    consent_at: Mapped[datetime] = mapped_column(nullable=False)
    status: Mapped[str] = mapped_column(String, nullable=False, default="active")
    __table_args__ = (UniqueConstraint("provider", "account_label", name="uq_connector_provider_label"),)


class ChunkAlias(Base):
    """Maps a replaced provisional chunk id to the chunk that replaced it (the
    one with the most overlapping text), so a citation id kept in conversation
    history still resolves after the version is upgraded. `new_chunk_id` is
    NULL when no new chunk overlaps enough (the citation then degrades to
    "no longer available"). Rows are written in the replacing transaction."""

    __tablename__ = "chunk_aliases"
    old_chunk_id: Mapped[str] = mapped_column(String, primary_key=True)
    new_chunk_id: Mapped[str | None] = mapped_column(String, nullable=True)
    evidence_version_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    overlap: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)


class IngestQueueItem(Base):
    """One persisted unit of tiered-indexing work: (source, file, tier).

    State machine (docket.documents.ingestion.queue): queued -> running ->
    done | queued (retry, `not_before` = backoff) | dead (dead-letter after
    `max_attempts`); `running` rows found at startup (kill -9) go back to
    queued. `prio_class` 0 = user-touched, 1 = recently modified, 2 = rest;
    claim order is (prio_class, recency bucket, size ascending)."""

    __tablename__ = "ingest_queue"
    id: Mapped[str] = mapped_column(String, primary_key=True, default=lambda: _new_id("q"))
    source_id: Mapped[str] = mapped_column(ForeignKey("sources.id"), nullable=False, index=True)
    file_path: Mapped[str] = mapped_column(Text, nullable=False)
    tier: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String, nullable=False, default="queued")
    prio_class: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    mtime: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    # Static sort key (calendar day of mtime) so the claim order is served by
    # `ix_ingest_queue_claim` instead of sorting the whole queue per claim.
    recency_day: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    byte_size: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    last_error: Mapped[str | None] = mapped_column(Text, nullable=True)
    not_before: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    enqueued_at: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    started_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    finished_at: Mapped[float | None] = mapped_column(Float, nullable=True)
    duration_s: Mapped[float | None] = mapped_column(Float, nullable=True)
    __table_args__ = (
        UniqueConstraint("source_id", "file_path", "tier", name="uq_ingest_queue_item"),
        Index(
            "ix_ingest_queue_claim", "tier", "state", "prio_class",
            text("recency_day DESC"), "byte_size", text("mtime DESC"), "id",
        ),
    )


class Document(Base):
    """Document-layer record for one evidence version: type, title, parties,
    dates, family and a short text used for document-level search. Derived
    deterministically from stored chunks (no re-parse); safe to rebuild."""

    __tablename__ = "documents"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    evidence_version_id: Mapped[str] = mapped_column(
        ForeignKey("evidence_versions.id", ondelete="CASCADE"), nullable=False, unique=True
    )
    source_id: Mapped[str] = mapped_column(String, nullable=False, index=True)
    file_name: Mapped[str | None] = mapped_column(String, nullable=True)
    doc_type: Mapped[str] = mapped_column(String, nullable=False, default="other")
    title: Mapped[str | None] = mapped_column(String, nullable=True)
    parties_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    dates_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    page_count: Mapped[int | None] = mapped_column(Integer, nullable=True)
    family_key: Mapped[str | None] = mapped_column(String, nullable=True, index=True)
    source_mtime: Mapped[float | None] = mapped_column(Float, nullable=True)
    doc_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    summary: Mapped[str | None] = mapped_column(Text, nullable=True)
    supersedes_document_id: Mapped[int | None] = mapped_column(Integer, nullable=True)
    # 'replaces' (amended-and-restated / replaces) or 'amends' (partial amendment).
    supersedes_kind: Mapped[str | None] = mapped_column(String, nullable=True)
    extractor_version: Mapped[str] = mapped_column(String, nullable=False, default="1")

    evidence_version: Mapped["EvidenceVersion"] = relationship(back_populates="document")
    fields: Mapped[list["DocumentField"]] = relationship(
        back_populates="document", cascade="all, delete-orphan"
    )


class DocumentField(Base):
    """One deterministically extracted contract field, with the chunk and
    character span that support it (so a citation is real)."""

    __tablename__ = "document_fields"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    field: Mapped[str] = mapped_column(String, nullable=False)
    value: Mapped[str | None] = mapped_column(Text, nullable=True)
    normalized: Mapped[str | None] = mapped_column(String, nullable=True)
    evidence_chunk_id: Mapped[str | None] = mapped_column(String, nullable=True)
    char_span: Mapped[str | None] = mapped_column(String, nullable=True)  # "start:end" in the chunk text
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.0)
    extractor_version: Mapped[str] = mapped_column(String, nullable=False, default="1")

    document: Mapped["Document"] = relationship(back_populates="fields")


class KagEntity(Base):
    """KAG-lite graph node: one normalised party/company name (shared by documents)."""

    __tablename__ = "kag_entities"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    norm: Mapped[str] = mapped_column(String, nullable=False, unique=True)
    display: Mapped[str] = mapped_column(String, nullable=False)
    kind: Mapped[str] = mapped_column(String, nullable=False, default="party")


class KagEntityVariant(Base):
    __tablename__ = "kag_entity_variants"

    entity_id: Mapped[int] = mapped_column(
        ForeignKey("kag_entities.id", ondelete="CASCADE"), primary_key=True
    )
    variant: Mapped[str] = mapped_column(String, primary_key=True, index=True)


class KagDocumentEntity(Base):
    """Edge document -> entity; `chunk_id` is the chunk the name was read from."""

    __tablename__ = "kag_document_entities"

    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), primary_key=True
    )
    entity_id: Mapped[int] = mapped_column(
        ForeignKey("kag_entities.id", ondelete="CASCADE"), primary_key=True, index=True
    )
    role: Mapped[str] = mapped_column(String, primary_key=True, default="party")
    chunk_id: Mapped[str | None] = mapped_column(String, nullable=True)
    # Provenance (migration 0019). One deterministic REPRESENTATIVE mention, not all mentions:
    # chunk-relative Python code-point offsets, end exclusive: chunk.text[span_start:span_end].
    # evidence_kind: 'span' | 'none'; NULL = legacy row (pre-0019), unverified.
    span_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    span_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_kind: Mapped[str | None] = mapped_column(String, nullable=True)


class KagDocumentClause(Base):
    """Edge document -> clause type -> chunk (deterministic keyword classification)."""

    __tablename__ = "kag_document_clauses"

    id: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    document_id: Mapped[int] = mapped_column(
        ForeignKey("documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    clause_type: Mapped[str] = mapped_column(String, nullable=False)
    chunk_id: Mapped[str] = mapped_column(String, nullable=False)
    confidence: Mapped[float] = mapped_column(Float, nullable=False, default=0.6)
    # Provenance (migration 0019): 'chunk' = chunk-level only (span stays NULL); NULL = legacy.
    span_start: Mapped[int | None] = mapped_column(Integer, nullable=True)
    span_end: Mapped[int | None] = mapped_column(Integer, nullable=True)
    evidence_kind: Mapped[str | None] = mapped_column(String, nullable=True)
