"""`IngestionPipeline` -- the incremental, per-source ingestion orchestrator.

Ties together, for one ``Source``: walking its folder, `EvidenceManager`
(store bytes + version tracking), `DoclingParser` (parse to markdown),
`chunk_document` (split into units/chunks), `ChunkWriter` (persist
`EvidenceUnit`/`Chunk` rows + the version-diff/reconcile-set lookups around
them), and `IndexManager` (embed + index). This replaces `archive/spike/ingest.py`'s
"drop everything and rebuild from scratch every run" behavior with a truly
incremental run: unchanged files are detected and skipped before any
parsing/chunking/embedding happens, and one bad file never aborts the rest
of the batch.

Two design decisions worth calling out explicitly (both requested by the
CP8 brief to be documented in code, not just in a report):

1. Unchanged-vs-changed detection. `EvidenceManager.ingest_file` returns an
   `EvidenceVersion` in both the "new/changed content" case (a freshly
   inserted row) and the "unchanged content" case (the existing current
   row, untouched) -- the return value alone doesn't say which happened.
   Rather than re-deriving the file's content hash ourselves (a second file
   read + hash, duplicating `EvidenceManager`'s own work), we snapshot the
   id of the source's *current* `EvidenceVersion` immediately before calling
   `ingest_file`, then compare it to the id of the version `ingest_file`
   returns: same id => unchanged, different id (or no prior current
   version) => new/changed. This is a single cheap indexed lookup
   (`evidence_versions.source_id`), not a re-read of the file.

   Same id doesn't automatically mean "no-op" any more (Upgrade doc 03
   section 4): it only does when that row's `status` is already `READY`
   (chunking + indexing already succeeded -- nothing useful to redo). If the
   bytes are unchanged but the existing row is `PENDING` (never got
   processed, e.g. an interrupted earlier run) or `FAILED` (processing
   raised last time), this pipeline still (re)runs parse/chunk/index against
   that same row instead of silently treating it as settled -- that's the
   `Failed -> Ready` transition. See `_ingest_one_file`.

   Deviation worth flagging: `EvidenceManager`'s "current version" lookup, as
   originally written, was scoped only by `source_id` -- correct for a
   source that maps to one file, but wrong for a multi-file "local_folder"
   source (this checkpoint's whole premise): ingesting file B under the same
   source_id would flip file A's still-current, still-unchanged version to
   `SUPERSEDED` (only one row can be "the" current version per source_id),
   so re-ingesting file A afterwards would look like a false "changed" every
   time -- breaking the exact idempotency this pipeline needs to prove.
   Fixed at the source: `EvidenceVersion` gained a nullable
   `file_path` column (migration `0002_evidence_version_file_path`), and
   `EvidenceManager._current_version`/`ingest_file` now scope "current" by
   (source_id, file_path). This pipeline's own before/after snapshot
   (`ChunkWriter.current_version_id`) is scoped the same way for the same
   reason.

2. Reconciliation timing: once per source, at the end of the run, NOT
   per-file. `IndexManager.reconcile_source(source_id, current_chunk_ids)`
   treats `current_chunk_ids` as the *complete* desired chunk_id set for the
   *entire* source (it diffs against `chunk_ids_for_source`, which has no
   per-file granularity -- see `docket.knowledge.index.vector_index`). Calling it
   per-file with only that one file's chunk_ids would therefore delete every
   *other* file's already-indexed chunks on each file's turn -- actively
   wrong, not just less efficient. So this pipeline processes every file
   first (each wrapped in its own try/except), then does exactly one
   reconcile pass over the union of all chunk_ids currently reachable from
   the source's *current* `EvidenceVersion`s (queried straight from the
   `chunks`/`evidence_versions` tables via `ChunkWriter.current_chunk_ids_for_source`,
   so it naturally includes unchanged files' untouched chunks and excludes
   stale chunks from now-superseded versions). The tradeoff: if the batch is
   interrupted mid-run, this final reconcile never happens and the index can
   keep serving some now-stale chunks until the next successful run. That's
   accepted deliberately -- never wrongly deleting a sibling file's good
   data is more important than always-freshest cleanup, and a subsequent
   run repairs it regardless.

   One knock-on consequence: if a previously-ingested file's content changes
   to something Docling can no longer parse, its `EvidenceVersion` still
   advances to the new (unparseable) content -- `EvidenceManager.ingest_file`
   stores raw bytes unconditionally, before parsing is attempted -- but no
   new `Chunk` rows get written for it. Because reconciliation only keeps
   chunks reachable from each source's *current* version, that file's
   previously-good chunks then fall out of the "current" set and get
   reconciled away. We keep this behavior rather than special-casing it:
   once content has demonstrably changed, continuing to serve chunks derived
   from the old content would misrepresent what the file currently contains.

3. Visual/formula-transcription passes are optional side passes layered on
   top of core ingestion, each gated by its own `Settings` flag and each
   delegated to its own collaborator: `settings.visual_index_enabled`
   (describes each page image via the VLM, embeds the description, and
   writes it to the `pages` LanceDB table -- `VisualIndexer.index_pages`)
   and `settings.formula_transcription_enabled` (VLM-transcribes each
   above-threshold detected formula region into an UNVERIFIED
   `EvidenceVersion.formula_transcriptions_json`, never promoted into
   searchable/citable evidence; see `docs/architecture/accuracy-evaluation.md`'s "Formula
   evidence and experiments" section -- `FormulaTranscriber.transcribe`).
   Both flags default to False and are independent of each other. Formula
   regions and page images themselves
   (`EvidenceVersion.formula_regions_json`/`page_images_json`) are captured
   and stored unconditionally on every fresh ingest, regardless of either
   flag -- only the VLM description/transcription step is gated.

   Because a flag can be flipped on *after* a file has already been
   ingested with it off, the unchanged-file path (point 1 above) doesn't
   just skip re-processing outright: for each unchanged file it also checks
   whether formula regions, page images, or (if enabled) formula
   transcriptions are still missing on that file's current
   `EvidenceVersion`, and backfills exactly the missing piece(s) in a
   single pass -- re-parsing (re-rendering pages via Docling) only when
   regions or page images themselves are missing, never when only
   transcriptions are missing (which read already-stored page images
   instead of re-rendering; see `FormulaTranscriber.transcribe`'s own
   docstring). This keeps a later flag flip cheap: it never forces a full
   re-ingest of previously-processed files.
"""

from __future__ import annotations

import dataclasses
import json
import logging
import tempfile
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from docket.core.writer_lock import WriterLock, lock_for_sessions, writer_operation
from docket.core.config import Settings
from docket.core.config import settings as _default_settings
from docket.core.db.models import (
    EvidenceVersion,
    IngestionJob,
    IngestionJobStatus,
    Source,
    SourceStatus,
    VersionStatus,
)
from docket.knowledge.evidence.originals import read_original_bytes
from docket.knowledge.evidence.manager import EvidenceManager
from docket.knowledge.index.manager import IndexManager
from docket.knowledge.index.visual_index import LancePageIndexWriter
from docket.inference.providers.gateway import InferenceGateway
from docket.documents.ingestion.chunk_writer import ChunkWriter
from docket.documents.ingestion.skips import (
    CONVERTER_MISSING,
    IGNORED,
    UNSUPPORTED_OTHER,
    INVALID_FILE,
    UNSUPPORTED_TYPE,
    SkippedFile,
    classify_exception,
    code_for_text,
    count_by_reason,
    relative_path,
)
from docket.documents.parsing.legacy_office import (
    LEGACY_EXTENSIONS,
    ConverterUnavailable,
    LegacyConverter,
)
from docket.documents.parsing.filecheck import InvalidFileError, check_file_signature
from docket.documents.ingestion.ignore import DiscoveryReport, IgnoreRules, escapes_root
from docket.documents.ingestion.job_results import JobFiles

from docket.documents.ingestion.failure import condense_error
from docket.documents.ingestion.ignore import discover as discover_files
from docket.documents.ingestion.formula_transcriber import FormulaTranscriber
from docket.knowledge.index.manifest import IndexManifestGuard
from docket.documents.ingestion.visual_indexer import VisualIndexer
from docket.documents.parsing.docling_wrapper import DoclingParser
from docket.documents import sandbox
from docket.documents.specialist import chunk_parsed, chunk_sections
from docket.documents.parsing.pptx_wrapper import PptxParser
from docket.documents.parsing.text_family import TEXT_EXTENSIONS, TextFamilyParser
from docket.documents.parsing.mail_family import MAIL_EXTENSIONS, MailParser
from docket.documents.parsing.recipes import (
    FAMILY_DOCLING,
    FAMILY_PPTX,
    FAMILY_XLSX,
    FAMILY_TEXT,
    FAMILY_MAIL,
    mail_recipe as build_mail_recipe,
    ChunkRecipe,
    pptx_recipe as build_pptx_recipe,
    recipe_family,
    pdf_recipes,
    repaired_pdf_recipe,
    DEFAULT_SPLITTER,
    xlsx_recipe as build_xlsx_recipe,
    text_recipe as build_text_recipe,
    csv_recipe,
)
from docket.documents.parsing import fast_text
from docket.documents.parsing.xlsx_wrapper import XlsxParser
from docket.knowledge.sources.manager import SourceManager, SourceNotFoundError
from docket.knowledge.sources.prune import supersede_and_deindex

# Deliberately narrow, spike-validated set. Broadening this to more of
# Docling's supported formats is a one-line change (add to the set); each
# addition just needs its own real-file smoke test, which is out of scope
# for this checkpoint.
DOCLING_EXTENSIONS = {".docx", ".pdf"}

# Native openpyxl path (see `docket.documents.parsing.xlsx_wrapper`/`xlsx_chunker`),
# first non-Docling format this pipeline ingests.
XLSX_EXTENSION = ".xlsx"

# Native python-pptx path (see
# `docket.documents.parsing.pptx_wrapper`/`pptx_chunker`).
PPTX_EXTENSION = ".pptx"
_STRUCTURE_ATTEMPTS = 3

SUPPORTED_EXTENSIONS = (
    DOCLING_EXTENSIONS | {XLSX_EXTENSION, PPTX_EXTENSION} | TEXT_EXTENSIONS | MAIL_EXTENSIONS | LEGACY_EXTENSIONS
)

# Recognized Excel-family extensions this pipeline explicitly refuses rather
# than silently never discovering (doc 02 section 3: "Unsupported ... inputs
# must produce explicit coverage/errors instead of empty successful
# results"). `.xls` is the legacy binary format openpyxl cannot read at all;
# `.xlsm` is structurally readable by the same openpyxl code path as
# `.xlsx` but untested for this checkpoint (doc 02 section 3: "Exact
# extensions ... must be tested before advertising them") -- both get a
# named, explicit per-file failure instead of an untested silent attempt.
UNSUPPORTED_EXCEL_EXTENSIONS = {".xlsm"}

# Legacy binary `.xls`/`.ppt` are no longer refused: with LibreOffice they are
# converted (see `docket.documents.parsing.legacy_office`); without it they are
# reported as skipped.
UNSUPPORTED_POWERPOINT_EXTENSIONS: set[str] = set()

UNSUPPORTED_EXTENSIONS = UNSUPPORTED_EXCEL_EXTENSIONS | UNSUPPORTED_POWERPOINT_EXTENSIONS

# Everything `_discover_files` walks the source folder for -- broader than
# `SUPPORTED_EXTENSIONS` so an unsupported format shows up as an explicit
# failed `FileIngestResult` instead of being invisible to the batch.
DISCOVERABLE_EXTENSIONS = SUPPORTED_EXTENSIONS | UNSUPPORTED_EXTENSIONS


logger = logging.getLogger(__name__)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UnsupportedFormatError(Exception):
    """Raised for a file whose extension is recognized as an Excel-family or
    PowerPoint-family format but not implemented (see
    `UNSUPPORTED_EXCEL_EXTENSIONS`/`UNSUPPORTED_POWERPOINT_EXTENSIONS`).
    Caught by the same per-file try/except as any other ingestion failure in
    `run_ingestion_for_source`, so it surfaces as one failed
    `FileIngestResult` rather than aborting the batch or silently vanishing."""

    def __init__(self, path: Path):
        self.path = path
        if path.suffix.lower() in UNSUPPORTED_POWERPOINT_EXTENSIONS:
            detail = "only .pptx is implemented"
        else:
            detail = "only .xlsx is implemented (macro-enabled .xlsm is not supported)"
        super().__init__(f"unsupported file format {path.suffix!r} for {path}: {detail}")


class SourceNotActiveError(Exception):
    """Raised when `run_ingestion_for_source` is asked to ingest a source
    that isn't ACTIVE or MISSING (e.g. revoked). No `IngestionJob` row is
    created for a call we refuse outright -- there's nothing to report a job
    status for.

    MISSING is allowed through (not just ACTIVE) so a source whose root was
    previously unreachable gets a chance to recover back to ACTIVE on its
    next scan -- see `run_ingestion_for_source`'s root-reachability check
    (Upgrade doc 03 section 6)."""

    def __init__(self, source_id: str, status: SourceStatus):
        self.source_id = source_id
        self.status = status
        super().__init__(
            f"source {source_id} is not active (status={status.value}); refusing to ingest"
        )


def _skip_code_for_path(path: Path, rules: IgnoreRules, root: Path) -> str:
    if path.suffix.lower() not in DISCOVERABLE_EXTENSIONS:
        return UNSUPPORTED_TYPE
    return IGNORED


def _result_for_exception(path: Path, exc: BaseException) -> "FileIngestResult":
    """A per-file exception as a result: a missing converter is an explicit
    "skipped" (nothing was attempted), everything else "failed"; both carry
    the skipped-files report code when it can be classified."""
    code = classify_exception(exc)
    status = "skipped" if code == CONVERTER_MISSING else "failed"
    return FileIngestResult(path=path, status=status, error=str(exc), skip_reason=code)


@dataclass
class FileIngestResult:
    path: Path
    # "ingested" | "unchanged" | "failed"; path-level runs
    # (`run_ingestion_for_paths`) also report "deleted" (the file is gone and
    # its version was superseded) and "skipped" (ignored, unsupported
    # extension, not a real document, or gone with nothing indexed).
    status: str
    error: str | None = None
    chunks_written: int = 0
    notice: str | None = None
    # Skipped-files report code (see `documents/ingestion/skips.py`) when this
    # file was not indexed for a classifiable reason.
    skip_reason: str | None = None


@dataclass(frozen=True)
class ProgressEvent:
    """Emitted around each file during a run. `kind` is "start" (before the
    file is processed; `result` is None) or "done" (after; `result` set).
    `index` is 1-based; `total` is known because discovery precedes the loop."""

    kind: str
    index: int
    total: int
    path: Path
    result: FileIngestResult | None = None


@dataclass(frozen=True)
class RechunkCandidate:
    """A version `--rechunk` would (re)process. `reason` is "stale" (READY,
    chunks carry a recipe other than the current one for its parser family)
    or "failed" (status FAILED)."""

    version_id: str
    path: Path
    reason: str


@dataclass
class RechunkReport:
    source_id: str
    candidates: list[RechunkCandidate] = field(default_factory=list)
    results: list[FileIngestResult] = field(default_factory=list)
    up_to_date: int = 0


@dataclass
class IngestionJobResult:
    source_id: str
    job_id: str
    status: str  # matches IngestionJobStatus
    files_processed: int
    files_failed: int
    file_results: list[FileIngestResult] = field(default_factory=list)
    # Discovery ignore rules (see `documents/ingestion/ignore.py`): how much
    # was skipped. Optional so existing constructors keep working.
    dirs_skipped: int = 0
    files_skipped: int = 0
    # Files skipped at discovery because their bytes do not match their
    # extension ("not a real document").
    invalid_skipped: int = 0
    # Skipped-files report: every file not indexed, by reason code (counts
    # only -- no contents), and the per-file listing (paths + codes).
    skipped_by_reason: dict[str, int] = field(default_factory=dict)
    skipped_files: list[SkippedFile] = field(default_factory=list)


class IngestionPipeline:
    def __init__(
        self,
        *,
        session_factory: sessionmaker,
        evidence_manager: EvidenceManager,
        parser: DoclingParser,
        index_manager: IndexManager,
        chunk_recipe: ChunkRecipe,
        gateway: InferenceGateway | None = None,
        visual_index_writer: LancePageIndexWriter | None = None,
        settings: Settings | None = None,
        chunk_writer: ChunkWriter | None = None,
        formula_transcriber: FormulaTranscriber | None = None,
        visual_indexer: VisualIndexer | None = None,
        xlsx_parser: XlsxParser | None = None,
        pptx_parser: PptxParser | None = None,
        xlsx_recipe: ChunkRecipe | None = None,
        pptx_recipe: ChunkRecipe | None = None,
        text_parser: TextFamilyParser | None = None,
        text_recipe: ChunkRecipe | None = None,
        source_manager: SourceManager | None = None,
        manifest_guard: IndexManifestGuard | None = None,
        writer_lock: WriterLock | None = None,
        mail_parser: MailParser | None = None,
        mail_recipe: ChunkRecipe | None = None,
        parse_pool=None,
        legacy_converter: LegacyConverter | None = None,
    ) -> None:
        self._legacy = legacy_converter if legacy_converter is not None else LegacyConverter(
            getattr(settings, "soffice_path", None),
            timeout_s=getattr(settings, "legacy_convert_timeout_s", 120.0),
            enabled=getattr(settings, "legacy_office_enabled", True),
        )
        # Optional `ParsePool`: Docling-family files are parsed ahead of the
        # writer in worker processes; everything else (and every write) stays
        # on this thread, in discovery order.
        self._parse_pool = parse_pool
        self._writer_lock = writer_lock or lock_for_sessions(session_factory)
        self._session_factory = session_factory
        self._evidence_manager = evidence_manager
        self._parser = parser
        self._index_manager = index_manager
        self._chunk_recipe = chunk_recipe
        # Unlike `DoclingParser` (expensive model loading, so every existing
        # caller builds and passes one explicitly), `XlsxParser` just reads
        # openpyxl's version -- cheap enough to default-construct here so no
        # existing caller needs to change.
        self._xlsx_parser = sandbox.confine(xlsx_parser if xlsx_parser is not None else XlsxParser())
        # Same reasoning as `_xlsx_parser` above: python-pptx does no model
        # loading, so a default instance is cheap enough to build here
        # without requiring every existing caller to pass one explicitly.
        self._pptx_parser = sandbox.confine(pptx_parser if pptx_parser is not None else PptxParser())
        self._text_parser = sandbox.confine(text_parser if text_parser is not None else TextFamilyParser())
        # `gateway`/`visual_index_writer` are only exercised when
        # `settings.visual_index_enabled` is True (see `VisualIndexer`).
        # `settings` defaults to the process-wide singleton (whose
        # `visual_index_enabled` default is False) rather than requiring
        # every existing caller/test to pass one -- see `AppContext`'s own
        # note on why it builds a fresh `Settings()` instead for the real
        # CLI wiring path.
        self._gateway = gateway
        self._visual_index_writer = visual_index_writer
        self._settings = settings if settings is not None else _default_settings
        self._mail_parser = mail_parser or MailParser(
            max_bytes=self._settings.mail_max_bytes, max_messages=self._settings.mail_max_messages)
        # One recipe per parser family, each hashing only what its chunker
        # depends on (see `docket.documents.parsing.recipes`). `chunk_recipe` is
        # the Docling text-path recipe.
        self._recipes: dict[str, ChunkRecipe] = {
            FAMILY_MAIL: mail_recipe or build_mail_recipe(
                self._settings, self._mail_parser.parser_name, self._mail_parser.parser_version),
            FAMILY_TEXT: text_recipe or build_text_recipe(
                self._settings, self._text_parser.parser_name, self._text_parser.parser_version),
            FAMILY_DOCLING: chunk_recipe,
            FAMILY_XLSX: xlsx_recipe
            if xlsx_recipe is not None
            else build_xlsx_recipe(
                self._settings, self._xlsx_parser.parser_name, self._xlsx_parser.parser_version
            ),
            FAMILY_PPTX: pptx_recipe
            if pptx_recipe is not None
            else build_pptx_recipe(
                self._settings, self._pptx_parser.parser_name, self._pptx_parser.parser_version
            ),
        }


        # Three collaborators, each built from these same params (matching
        # `IndexManager`'s dependency-injection precedent: real components
        # get constructed with already-built collaborators rather than raw
        # params). Each is also independently overridable, mainly so tests
        # can construct one directly without a full `IngestionPipeline`.
        # All three share this pipeline's own `session_factory` instance --
        # see the module docstring's point 2 on why each collaborator opens
        # its own session context rather than sharing one long-lived session.
        self._chunk_writer = (
            chunk_writer
            if chunk_writer is not None
            else ChunkWriter(session_factory=session_factory, chunk_recipe=chunk_recipe)
        )
        self._mail_parser = sandbox.confine(self._mail_parser)
        self._formula_transcriber = (
            formula_transcriber
            if formula_transcriber is not None
            else FormulaTranscriber(
                session_factory=session_factory,
                store=evidence_manager.store,
                gateway=gateway,
                settings=self._settings,
            )
        )
        self._visual_indexer = (
            visual_indexer
            if visual_indexer is not None
            else VisualIndexer(
                session_factory=session_factory,
                store=evidence_manager.store,
                gateway=gateway,
                visual_index_writer=visual_index_writer,
                settings=self._settings,
                manifest_guard=manifest_guard,
            )
        )
        # Cheap to default-construct (just wraps session_factory), same
        # reasoning as `_xlsx_parser`/`_pptx_parser` above -- used only for
        # the ACTIVE<->MISSING root-reachability hook below (Upgrade doc 03
        # section 6).
        self._source_manager = (
            source_manager if source_manager is not None else SourceManager(session_factory)
        )

    def run_ingestion_for_paths(self, *args, **kwargs) -> IngestionJobResult:
        try:
            return self._run_ingestion_for_paths_impl(*args, **kwargs)
        finally:
            self._release_pool_workers()

    def run_ingestion_for_source(self, *args, **kwargs) -> IngestionJobResult:
        try:
            return self._run_ingestion_for_source_impl(*args, **kwargs)
        finally:
            self._release_pool_workers()

    def _release_pool_workers(self) -> None:
        """Free the parse workers' memory once a run ends (restart is lazy)."""
        if self._parse_pool is not None:
            self._parse_pool.shutdown_workers()
        sandbox.shutdown()

    # -- internal helpers ---------------------------------------------------

    def _is_pooled_family(self, path: Path) -> bool:
        return path.suffix.lower() in DOCLING_EXTENSIONS

    def _reset_pool(self) -> None:
        if self._parse_pool is not None:
            self._parse_pool.reset()

    def _prefetch(self, source_id: str, files: list[Path], index: int) -> None:
        """Keep the parse pool's look-ahead window full (index is 0-based, the
        file about to be ingested). Skips files that look unchanged."""
        pool = self._parse_pool
        if pool is None:
            return
        for path in files[index : index + pool.window]:
            if pool.in_flight() >= pool.window:
                break
            if self._is_pooled_family(path) and not self._evidence_manager.looks_unchanged(
                source_id, path
            ):
                pool.submit(source_id, path)

    def _recipe_for(self, family: str, path: Path | str | None) -> ChunkRecipe:
        """The current recipe for a file of `family` at `path`."""
        if (
            family == FAMILY_DOCLING
            and path is not None
            and Path(path).suffix.lower() == ".pdf"
            and self._settings.pdf_table_repair
        ):
            return repaired_pdf_recipe(self._recipes[family])
        if family == FAMILY_TEXT and path is not None and Path(path).suffix.lower() == ".csv":
            return csv_recipe(self._recipes[family])
        return self._recipes[family]

    def _current_recipe_ids(self, file_path: str | None) -> list[set[str]]:
        """Chunk-recipe sets that count as up to date for a file. A PDF read
        with or without the table repair is current: changing the repair never
        offers an indexed document for re-preparation."""
        family = recipe_family(file_path)
        recipe = self._recipes[family]
        if family == FAMILY_DOCLING and file_path and Path(file_path).suffix.lower() == ".pdf":
            return [{known.id} for known in pdf_recipes(recipe)]
        return [{self._recipe_for(family, file_path).id}]

    def _try_clone_duplicate(self, source_id: str, path: Path, evidence_version) -> int | None:
        """If another READY version holds identical bytes (a copy under a
        different path), clone its parsed units/chunks (and reuse its vectors
        when the index text is unchanged) instead of parsing and embedding
        again. Provenance stays per path: the new version keeps its own
        `file_path`, units and chunk ids. Skipped when the visual index or
        formula transcription is on (those need per-version page work)."""
        s = self._settings
        if not getattr(s, "reuse_duplicate_content", True):
            return None
        if evidence_version.status == VersionStatus.TEXT_READY:
            # Provisional chunks exist: the atomic Tier-2 upgrade replaces
            # them; cloning would clear them non-atomically.
            return None
        if s.visual_index_enabled or s.formula_transcription_enabled:
            return None
        recipe = self._recipe_for(FAMILY_DOCLING, path)
        donor_id = self._chunk_writer.find_clone_donor(
            content_hash=evidence_version.content_hash,
            exclude_version_id=evidence_version.id,
            parser_name=self._parser.parser_name,
            parser_version=self._parser.parser_version,
            recipe_id=recipe.id,
        )
        if donor_id is None:
            return None
        self._clear_version_chunks(evidence_version.id)
        self._chunk_writer.ensure_recipe_row(recipe)
        records, donors = self._chunk_writer.clone_version(
            donor_version_id=donor_id, new_version_id=evidence_version.id, recipe=recipe
        )
        self._index_manager.upsert_cloned_chunks(records, donors)
        if self._parse_pool is not None:
            self._parse_pool.discard(source_id, path)
        return len(records)

    def _parse_converted(self, parse, source_id: str, path: Path):
        """Legacy Office file: convert to a temp modern copy, parse that, and
        point the result back at the ORIGINAL (the copy is never evidence)."""
        with self._legacy.converted(path) as converted:
            parsed = parse(source_id, converted)
        return dataclasses.replace(parsed, source_path=path)

    def _parse_file(self, parse, source_id: str, path: Path):
        if path.suffix.lower() in LEGACY_EXTENSIONS:
            return self._parse_converted(parse, source_id, path)
        return parse(source_id, path)

    def _parse_docling(self, source_id: str, path: Path, version: EvidenceVersion):
        legacy = path.suffix.lower() in LEGACY_EXTENSIONS
        pool = self._parse_pool
        if pool is not None and not legacy:
            parsed = pool.take(source_id, path)
            # A look-ahead result counts only when it was read from exactly the bytes stored for this version.
            if parsed is not None and getattr(parsed, "source_digest", None) == version.content_hash:
                return parsed
        if legacy:
            parse = lambda sid, p: self._parse_converted(self._parser.parse, sid, p)  # noqa: E731
        else:
            parse = pool.parse if pool is not None else self._parser.parse
        return self._parse_snapshot(version, source_id, path, parse)

    def _parse_snapshot(self, version: EvidenceVersion, source_id: str, path: Path, parse):
        """`parse(source_id, file)` over the bytes stored for `version`, never whatever the live file has become: the
        indexed text and the cited evidence are then the same bytes. In reference mode no copy is kept, so the live file
        is read and must still hash to the version afterwards."""
        store = self._evidence_manager.store
        if not store.exists(version.content_hash):
            parsed = parse(source_id, path)
            self._require_same_bytes(version, path)
            return parsed
        with tempfile.TemporaryDirectory(prefix="docket-parse-") as tmp:
            copy = Path(tmp) / path.name  # the same name: the spreadsheet context reads labels from it
            copy.write_bytes(store.get(version.content_hash))
            try:
                parsed = parse(source_id, copy)
            except Exception as exc:
                if getattr(exc, "path", None) == copy and hasattr(exc, "cause"):
                    raise type(exc)(source_id, path, exc.cause) from exc
                raise
        if dataclasses.is_dataclass(parsed) and hasattr(parsed, "source_path"):
            parsed = dataclasses.replace(parsed, source_path=path)
        return parsed

    def _require_same_bytes(self, version: EvidenceVersion, path: Path) -> None:
        if self._evidence_manager.store.hash_file(path)[0] != version.content_hash:
            raise OSError(f"{path.name} changed while it was being read; it will be read again")

    def _check_file_size(self, path: Path) -> None:
        cap = getattr(self._settings, "max_file_bytes", 0)
        if cap and cap > 0:
            try:
                size = path.stat().st_size
            except OSError:
                return
            if size > cap:
                raise ValueError(f"file too large: {size} bytes exceeds the {cap} byte limit")

    def _load_active_source(self, source_id: str) -> Source:
        with self._session_factory() as session:
            source = session.get(Source, source_id)
            if source is None:
                raise SourceNotFoundError(source_id)
            # MISSING is allowed through alongside ACTIVE (not just ACTIVE):
            # a source whose root was previously unreachable needs to keep
            # attempting runs so `_check_root_reachable` below has a chance
            # to flip it back to ACTIVE. REVOKED/TOMBSTONED/
            # HARD_DELETE_PENDING/DELETED all still refuse outright.
            if source.status not in (SourceStatus.ACTIVE, SourceStatus.MISSING):
                raise SourceNotActiveError(source_id, source.status)
            return source

    def _check_root_reachable(self, source: Source) -> bool:
        """Local-folder root-reachability check (Upgrade doc 03 section 6):
        distinct from a single file going missing mid-batch (an ordinary
        per-file failure, already handled by `_ingest_one_file`'s own
        try/except) -- this is "the source's root itself is currently
        inaccessible", e.g. an unmounted/renamed/deleted folder.

        Drives the `ACTIVE <-> MISSING` transition directly: flips to
        MISSING on first finding the root unreachable, flips back to ACTIVE
        on the next run that finds it reachable again. Never escalates to
        TOMBSTONED itself -- that requires a separate, explicit, confirmed-
        deletion signal (`SourceManager.mark_tombstoned`), which no
        local-folder signal today can distinguish from "still trying".
        """
        root = Path(source.path)
        reachable = root.exists() and root.is_dir()
        if reachable:
            if source.status == SourceStatus.MISSING:
                self._source_manager.mark_reachable(source.id)
        else:
            if source.status == SourceStatus.ACTIVE:
                self._source_manager.mark_unreachable(source.id)
        return reachable

    def _clear_version_chunks(self, evidence_version_id: str) -> None:
        """Drop a version's prior units/chunks and their index entries before
        rebuilding (retry of a PENDING/FAILED version that already persisted
        rows). Index entries go first, so a failure here leaves the SQLite
        rows as the record of what still needs removing."""
        self._index_manager.delete_chunks(
            self._chunk_writer.chunk_ids_for_version(evidence_version_id)
        )
        self._chunk_writer.delete_units_and_chunks(evidence_version_id)

    def _parse_for_family(self, family: str, source_id: str, path: Path):
        if family == FAMILY_MAIL:
            return self._mail_parser.parse(source_id, path)
        if family == FAMILY_TEXT:
            return self._text_parser.parse(source_id, path)
        if family == FAMILY_XLSX:
            return self._parse_file(self._xlsx_parser.parse, source_id, path)
        if family == FAMILY_PPTX:
            return self._parse_file(self._pptx_parser.parse, source_id, path)
        return self._parse_file(self._parser.parse, source_id, path)

    def _chunk_family(self, family: str, evidence_version_id: str, parsed, recipe: ChunkRecipe):
        """Chunk `parsed` (see `docket.documents.specialist`) and record the decoding manifests the readers rely on.
        Pure with respect to the index."""
        units, chunks, additions = chunk_parsed(
            family, parsed, settings=self._settings, recipe=recipe, document_chunks=self._chunk_document
        )
        if additions:
            with self._session_factory() as session:
                original_hash = session.get(EvidenceVersion, evidence_version_id).content_hash
            store = self._evidence_manager.store
            manifest = store.read_manifest(original_hash)
            manifest.update(additions)
            store.write_manifest(original_hash, manifest)
        return units, chunks

    def _chunk_document(self, text: str, recipe: ChunkRecipe, parsed):
        native = getattr(self._settings, "native_document_chunking", False)
        return chunk_sections(text, recipe, parsed, native=native)

    def _version_status(self, evidence_version_id: str) -> VersionStatus | None:
        with self._session_factory() as session:
            version = session.get(EvidenceVersion, evidence_version_id)
            return None if version is None else version.status

    def _chunk_and_index_version(
        self, family: str, source_id: str, evidence_version_id: str, parsed
    ) -> list:
        """Chunk `parsed` with the family's chunker + current recipe, replace
        the version's units/chunks (and index entries), and index the new
        chunks. Shared by normal ingestion and `--rechunk`.

        A TEXT_READY version (Tier 1 done) takes the atomic upgrade path
        instead: vectors are appended first, then ONE SQLite transaction swaps
        the provisional chunks and their FTS rows for the full ones and flips
        the version to READY (see `ChunkWriter.replace_version_content`)."""
        recipe = self._recipe_for(family, getattr(parsed, "source_path", None))
        units, chunks = self._chunk_family(family, evidence_version_id, parsed, recipe)
        if not chunks:
            self._record_no_content(evidence_version_id)
        if self._version_status(evidence_version_id) == VersionStatus.TEXT_READY:
            records = self._upgrade_text_ready(source_id, evidence_version_id, units, chunks, recipe)
            self._capture_structure(evidence_version_id, parsed)
            return records
        self._clear_version_chunks(evidence_version_id)
        self._chunk_writer.ensure_recipe_row(recipe)
        records = self._chunk_writer.persist_units_and_chunks(
            source_id=source_id,
            evidence_version_id=evidence_version_id,
            units=units,
            chunks=chunks,
            recipe=recipe,
        )
        self._index_manager.upsert_chunks(records)
        self._capture_structure(evidence_version_id, parsed)
        return records

    def _record_no_content(self, evidence_version_id: str) -> None:
        """Say so when a file was read and nothing in it can be searched (images only, an empty sheet)."""
        with self._session_factory() as session:
            original_hash = session.get(EvidenceVersion, evidence_version_id).content_hash
        store = self._evidence_manager.store
        manifest = store.read_manifest(original_hash)
        manifest["coverage"] = "no_extractable_content"
        store.write_manifest(original_hash, manifest)
        logger.warning("no searchable text was extracted from version %s", evidence_version_id)

    def _record_unread_shapes(self, evidence_version_id: str, presentation) -> None:
        """Keep the parser's list of pictures, SmartArt and other shapes it could not read, so coverage can say so."""
        unread = [{"slide": slide.slide_number, "shape": shape.shape_name, "type": shape.shape_type}
                  for slide in presentation.slides for shape in slide.unextracted_shapes]
        if not unread:
            return
        with self._session_factory() as session:
            original_hash = session.get(EvidenceVersion, evidence_version_id).content_hash
        store = self._evidence_manager.store
        manifest = store.read_manifest(original_hash)
        manifest["unread_shapes"] = unread[:500]
        manifest["unread_shape_count"] = len(unread)
        store.write_manifest(original_hash, manifest)
        logger.warning("%d shapes in version %s could not be read", len(unread), evidence_version_id)

    def _capture_structure(self, evidence_version_id: str, parsed) -> None:
        """Structured-evidence record for a freshly chunked version (flag-gated;
        never raises: the chunks are the evidence, with or without it)."""
        if not getattr(self._settings, "structured_evidence", False):
            return
        try:
            from docket.documents.structure.build import capture

            capture(self._session_factory, self._evidence_manager.store, evidence_version_id, parsed)
        except Exception:  # noqa: BLE001
            logger.warning(
                "Could not store structured evidence for %s", evidence_version_id, exc_info=True
            )
            self._note_structure_failure(evidence_version_id)

    def _structure_manifest(self, evidence_version_id: str) -> tuple[str, dict]:
        with self._session_factory() as session:
            original_hash = session.get(EvidenceVersion, evidence_version_id).content_hash
        return original_hash, self._evidence_manager.store.read_manifest(original_hash)

    def _note_structure_failure(self, evidence_version_id: str) -> None:
        """Remember that tables of this version are unavailable, so that a later pass tries again."""
        try:
            original_hash, manifest = self._structure_manifest(evidence_version_id)
            manifest["structure_failures"] = int(manifest.get("structure_failures", 0)) + 1
            self._evidence_manager.store.write_manifest(original_hash, manifest)
        except Exception:  # noqa: BLE001
            logger.warning("could not record the structure failure of %s", evidence_version_id, exc_info=True)

    def _repair_structure(self, source_id: str, path: Path) -> None:
        """For an unchanged file whose structure capture failed: build it again from the stored bytes, without
        re-chunking or re-embedding. Gives up after `_STRUCTURE_ATTEMPTS`; never raises."""
        if not getattr(self._settings, "structured_evidence", False):
            return
        version_id = self._chunk_writer.current_version_id(source_id, str(path))
        if version_id is None:
            return
        try:
            original_hash, manifest = self._structure_manifest(version_id)
            if not 0 < int(manifest.get("structure_failures", 0)) < _STRUCTURE_ATTEMPTS:
                return
            from docket.documents.structure.build import build_for_version

            build_for_version(self._session_factory, self._evidence_manager.store, version_id, settings=self._settings)
            manifest.pop("structure_failures")
            self._evidence_manager.store.write_manifest(original_hash, manifest)
        except Exception:  # noqa: BLE001
            logger.warning("structured evidence is still unavailable for %s", version_id, exc_info=True)
            self._note_structure_failure(version_id)

    def _upgrade_text_ready(
        self, source_id: str, evidence_version_id: str, units, chunks, recipe: ChunkRecipe
    ) -> list:
        """Tier 2 for a TEXT_READY version. Order matters for crash safety:
        (1) append vector rows for the NEW chunk ids -- invisible to search
        because the version is still TEXT_READY and the vector leg only
        serves READY; (2) one transaction replaces provisional chunks + FTS
        rows with the full ones and sets READY. A crash before (2) leaves the
        provisional chunks untouched (plus unreachable vector rows that a retry
        reuses or reconcile removes); a crash after leaves READY."""
        with self._session_factory() as session:
            file_path = session.get(EvidenceVersion, evidence_version_id).file_path
        self._chunk_writer.ensure_recipe_row(recipe)
        built = self._chunk_writer.build_rows(
            source_id=source_id, evidence_version_id=evidence_version_id,
            file_path=file_path, units=units, chunks=chunks, recipe=recipe,
        )
        self._index_manager.append_vectors(built.records)
        self._chunk_writer.replace_version_content(
            fts=self._index_manager.fts_writer, evidence_version_id=evidence_version_id,
            built=built, new_status=VersionStatus.READY, record_aliases=True,
        )
        return built.records

    def _document_hook(self, evidence_version_id: str) -> None:
        """Document-layer record for a READY version (flag-gated; never raises)."""
        if getattr(self._settings, "documents_build_enabled", False):
            from docket.knowledge.documents.builder import build_for_version

            build_for_version(
                self._session_factory, evidence_version_id,
                str(getattr(self._settings, "kag_scoping", "off")).lower() in ("on", "1", "true", "yes"),
            )

    def _drop_superseded_index_entries(
        self, before_id: str | None, evidence_version: EvidenceVersion
    ) -> None:
        """`EvidenceManager.ingest_file` flips the previous current version
        to SUPERSEDED when content changed; remove its index entries now
        rather than waiting for the end-of-run reconcile (which stays as the
        repair path)."""
        if before_id is not None and before_id != evidence_version.id:
            self._index_manager.delete_version(before_id)
            from docket.knowledge.documents.builder import delete_for_version

            delete_for_version(self._session_factory, before_id)

    def _discover_files(self, root: Path) -> list[Path]:
        """Recursively walk `root` for ingestable files. Recursive (not just
        the top level) because a "local_folder" source is meant to cover the
        whole tree under that folder, not just its immediate children.

        Directories matching the ignore rules (hidden, virtualenvs,
        site-packages, node_modules, ... plus `.docketignore`) are pruned;
        see `docket.documents.ingestion.ignore`."""
        return self._discover(root).files

    def _discover(self, root: Path, rules_json: str | None = None) -> DiscoveryReport:
        return discover_files(
            root,
            extensions=DISCOVERABLE_EXTENSIONS,
            enabled=bool(getattr(self._settings, "ingest_ignore_enabled", True)),
            extra_rules=rules_json,
            track_skips=True,
        )

    def _require_converter(self, path: Path) -> None:
        """Legacy Office file without a usable LibreOffice: refuse BEFORE any
        evidence is created (it is reported as skipped, not failed)."""
        if path.suffix.lower() in LEGACY_EXTENSIONS and not self._legacy.available():
            raise ConverterUnavailable(self._legacy.unavailable_reason())

    def _ingest_one_file(self, source_id: str, path: Path) -> FileIngestResult:
        result = self._ingest_file_by_family(source_id, path)
        if result.status == "unchanged":
            self._repair_structure(source_id, path)
        return result

    def _ingest_file_by_family(self, source_id: str, path: Path) -> FileIngestResult:
        suffix = path.suffix.lower()
        self._check_file_size(path)
        self._require_converter(path)

        if suffix in MAIL_EXTENSIONS:
            return self._ingest_one_mail_file(source_id, path)
        if suffix in TEXT_EXTENSIONS:
            return self._ingest_one_text_file(source_id, path)

        if suffix in UNSUPPORTED_EXTENSIONS:
            # Discovered deliberately (see DISCOVERABLE_EXTENSIONS) so this
            # is an explicit per-file failure, not a silent omission from
            # the batch.
            raise UnsupportedFormatError(path)

        if suffix in (XLSX_EXTENSION, ".xls"):
            return self._ingest_one_xlsx_file(source_id, path)

        if suffix in (PPTX_EXTENSION, ".ppt"):
            return self._ingest_one_pptx_file(source_id, path)

        before_id = self._chunk_writer.current_version_id(source_id, str(path))

        evidence_version = self._evidence_manager.ingest_file(
            source_id,
            path,
            parser_name=self._parser.parser_name,
            parser_version=self._parser.parser_version,
        )
        self._drop_superseded_index_entries(before_id, evidence_version)

        if evidence_version.id == before_id and evidence_version.status == VersionStatus.READY:
            # Unchanged bytes AND already fully processed: a genuine no-op
            # for parsing/chunking/indexing. The only thing left to check is
            # whether a flag flipped on *after* this version was last
            # processed (visual index / formula transcription), which is
            # handled by a narrower backfill pass below, not a full re-ingest.
            needs_formula_backfill = evidence_version.formula_regions_json is None
            needs_page_image_backfill = (
                evidence_version.page_images_json is None
                and self._settings.page_images_needed
            )
            needs_transcription_backfill = (
                self._settings.formula_transcription_enabled
                and evidence_version.formula_transcriptions_json is None
            )
            if needs_formula_backfill or needs_page_image_backfill or needs_transcription_backfill:
                # Backfill coordinates/images/transcriptions on legacy
                # versions without replacing their chunks.
                if needs_formula_backfill or needs_page_image_backfill:
                    # Only this branch re-parses (and so re-renders
                    # pages) -- something is genuinely missing that can
                    # only come from Docling.
                    parsed = self._parse_docling(source_id, path, evidence_version)
                    if needs_formula_backfill:
                        self._formula_transcriber.save_regions(
                            evidence_version.id, parsed.formula_regions
                        )
                    formula_regions = parsed.formula_regions
                    if needs_page_image_backfill:
                        page_image_hashes = self._visual_indexer.save_page_images(
                            evidence_version.id, parsed.page_images
                        )
                        if self._settings.visual_index_enabled:
                            self._visual_indexer.index_pages(
                                evidence_version_id=evidence_version.id,
                                source_id=source_id,
                                page_images=parsed.page_images,
                            )
                    else:
                        page_image_hashes = json.loads(evidence_version.page_images_json or "{}")
                else:
                    # Regions + page images are already stored;
                    # transcription is the only thing missing (e.g. the
                    # flag was just turned on). Load both straight from
                    # the DB/store rather than re-parsing, which would
                    # re-render every page for nothing -- transcription
                    # only ever depends on page images already existing.
                    formula_regions = json.loads(evidence_version.formula_regions_json)
                    page_image_hashes = json.loads(evidence_version.page_images_json or "{}")

                if needs_transcription_backfill:
                    self._formula_transcriber.transcribe(
                        evidence_version_id=evidence_version.id,
                        formula_regions=formula_regions,
                        page_image_hashes=page_image_hashes,
                    )
            return FileIngestResult(path=path, status="unchanged")

        # Either genuinely new/changed content (different id), or unchanged
        # content whose current row is PENDING (never processed) or FAILED
        # (processing raised last time) -- either way, (re)run the full
        # parse/chunk/index pipeline against `evidence_version`, tracking its
        # outcome via `status` (Upgrade doc 03 section 4). A corrupt/
        # unparseable file raises here; the caller (`run_ingestion_for_source`)
        # catches it per-file so one bad file never aborts the batch -- this
        # try/except exists only to record FAILED before letting that
        # exception propagate, not to change how it's handled.
        try:
            cloned = self._try_clone_duplicate(source_id, path, evidence_version)
            if cloned is not None:
                self._evidence_manager.mark_version_status(evidence_version.id, VersionStatus.READY)
                self._document_hook(evidence_version.id)
                return FileIngestResult(path=path, status="ingested", chunks_written=cloned)
            parsed = self._parse_docling(source_id, path, evidence_version)
            self._formula_transcriber.save_regions(evidence_version.id, parsed.formula_regions)
            # Page images are only generated/stored when something consumes
            # them (`Settings.page_images_needed`); otherwise
            # `page_images_json` stays NULL, which the unchanged-file
            # backfill above treats as "images wanted later" only once a
            # consumer is switched on.
            page_image_hashes = (
                self._visual_indexer.save_page_images(evidence_version.id, parsed.page_images)
                if self._settings.page_images_needed
                else {}
            )
            if self._settings.visual_index_enabled:
                self._visual_indexer.index_pages(
                    evidence_version_id=evidence_version.id,
                    source_id=source_id,
                    page_images=parsed.page_images,
                )
            if self._settings.formula_transcription_enabled:
                self._formula_transcriber.transcribe(
                    evidence_version_id=evidence_version.id,
                    formula_regions=parsed.formula_regions,
                    page_image_hashes=page_image_hashes,
                )
            records = self._chunk_and_index_version(
                FAMILY_DOCLING, source_id, evidence_version.id, parsed
            )
        except Exception as exc:
            self._evidence_manager.mark_version_status(
                evidence_version.id, VersionStatus.FAILED, failure_reason=condense_error(exc)
            )
            raise

        self._evidence_manager.mark_version_status(evidence_version.id, VersionStatus.READY)
        self._document_hook(evidence_version.id)
        return FileIngestResult(path=path, status="ingested", chunks_written=len(records))

    def _ingest_one_xlsx_file(self, source_id: str, path: Path) -> FileIngestResult:
        """Native `.xlsx` counterpart to the Docling branch in
        `_ingest_one_file` above -- same before/after unchanged-detection and
        PENDING/READY/FAILED lifecycle, via `XlsxParser`/`chunk_workbook`
        instead of `DoclingParser`/`chunk_document`. No formula-transcription
        or visual-index side passes apply here: those are Docling-specific
        (page images and cropped formula regions don't exist for a
        spreadsheet) -- doc 02 section 4/6.
        """
        before_id = self._chunk_writer.current_version_id(source_id, str(path))

        evidence_version = self._evidence_manager.ingest_file(
            source_id,
            path,
            parser_name=self._xlsx_parser.parser_name,
            parser_version=self._xlsx_parser.parser_version,
        )
        self._drop_superseded_index_entries(before_id, evidence_version)

        if evidence_version.id == before_id and evidence_version.status == VersionStatus.READY:
            # Genuine no-op: unchanged bytes, already fully processed. There
            # is no spreadsheet equivalent of the Docling branch's formula-
            # region/page-image backfill -- nothing further to check.
            return FileIngestResult(path=path, status="unchanged")

        try:
            workbook = self._parse_snapshot(
                evidence_version, source_id, path, lambda sid, p: self._parse_file(self._xlsx_parser.parse, sid, p))
            records = self._chunk_and_index_version(
                FAMILY_XLSX, source_id, evidence_version.id, workbook
            )
        except Exception as exc:
            self._evidence_manager.mark_version_status(
                evidence_version.id, VersionStatus.FAILED, failure_reason=condense_error(exc)
            )
            raise

        self._evidence_manager.mark_version_status(evidence_version.id, VersionStatus.READY)
        self._document_hook(evidence_version.id)
        return FileIngestResult(path=path, status="ingested", chunks_written=len(records))

    def _ingest_one_pptx_file(self, source_id: str, path: Path) -> FileIngestResult:
        """Native `.pptx` counterpart to `_ingest_one_xlsx_file` above --
        same before/after unchanged-detection and PENDING/READY/FAILED
        lifecycle, via `PptxParser`/`chunk_presentation` instead of
        `XlsxParser`/`chunk_workbook`. No formula-transcription or
        visual-index side passes apply here: those are Docling-specific
        (page images don't exist for a presentation) -- doc 02 section 3/6.
        """
        before_id = self._chunk_writer.current_version_id(source_id, str(path))

        evidence_version = self._evidence_manager.ingest_file(
            source_id,
            path,
            parser_name=self._pptx_parser.parser_name,
            parser_version=self._pptx_parser.parser_version,
        )
        self._drop_superseded_index_entries(before_id, evidence_version)

        if evidence_version.id == before_id and evidence_version.status == VersionStatus.READY:
            # Genuine no-op: unchanged bytes, already fully processed. There
            # is no presentation equivalent of the Docling branch's formula-
            # region/page-image backfill -- nothing further to check.
            return FileIngestResult(path=path, status="unchanged")

        try:
            presentation = self._parse_snapshot(
                evidence_version, source_id, path, lambda sid, p: self._parse_file(self._pptx_parser.parse, sid, p))
            records = self._chunk_and_index_version(
                FAMILY_PPTX, source_id, evidence_version.id, presentation
            )
            self._record_unread_shapes(evidence_version.id, presentation)
        except Exception as exc:
            self._evidence_manager.mark_version_status(
                evidence_version.id, VersionStatus.FAILED, failure_reason=condense_error(exc)
            )
            raise

        self._evidence_manager.mark_version_status(evidence_version.id, VersionStatus.READY)
        self._document_hook(evidence_version.id)
        return FileIngestResult(path=path, status="ingested", chunks_written=len(records))

    def _ingest_one_text_file(self, source_id: str, path: Path) -> FileIngestResult:
        check_file_signature(path)
        before_id = self._chunk_writer.current_version_id(source_id, str(path))
        version = self._evidence_manager.ingest_file(
            source_id, path, parser_name=self._text_parser.parser_name,
            parser_version=self._text_parser.parser_version)
        self._drop_superseded_index_entries(before_id, version)
        if version.id == before_id and version.status == VersionStatus.READY:
            return FileIngestResult(path=path, status="unchanged")
        try:
            parsed = self._parse_snapshot(version, source_id, path, self._text_parser.parse)
            records = self._chunk_and_index_version(FAMILY_TEXT, source_id, version.id, parsed)
        except Exception as exc:
            self._evidence_manager.mark_version_status(
                version.id, VersionStatus.FAILED, failure_reason=condense_error(exc))
            raise
        self._evidence_manager.mark_version_status(version.id, VersionStatus.READY)
        self._document_hook(version.id)
        notice = None
        if parsed.decoded.lossy:
            notice = "The text encoding could not be established; some characters may be wrong."
        return FileIngestResult(path=path, status="ingested", chunks_written=len(records), notice=notice)

    def _ingest_one_mail_file(self, source_id: str, path: Path) -> FileIngestResult:
        snapshot = self._mail_parser.snapshot(path)
        check_file_signature(path)
        before_id = self._chunk_writer.current_version_id(source_id, str(path))
        version = self._evidence_manager.ingest_file(source_id, path,
            parser_name=self._mail_parser.parser_name, parser_version=self._mail_parser.parser_version, snapshot=snapshot)
        self._drop_superseded_index_entries(before_id, version)
        recipe_ids = self._chunk_writer.chunk_recipe_ids_by_version(source_id).get(version.id, set())
        if version.id == before_id and version.status == VersionStatus.READY and recipe_ids == {self._recipes[FAMILY_MAIL].id}:
            notice = self._evidence_manager.store.read_manifest(version.content_hash).get("mail", {}).get("partial_notice")
            return FileIngestResult(path, "unchanged", notice=notice)
        try:
            parsed = self._mail_parser.parse(source_id, path, snapshot=snapshot)
            records = self._chunk_and_index_version(FAMILY_MAIL, source_id, version.id, parsed)
        except Exception as exc:
            self._evidence_manager.mark_version_status(version.id, VersionStatus.FAILED, failure_reason=condense_error(exc))
            raise
        self._evidence_manager.mark_version_status(version.id, VersionStatus.READY)
        self._document_hook(version.id)
        return FileIngestResult(path, "ingested", chunks_written=len(records), notice=parsed.notice)

    # -- tiered indexing ----------------------------------------------------

    def tier1_recipe(self) -> ChunkRecipe:
        """Recipe of the provisional chunks of the Docling family (fast text
        for PDF/docx). A distinct parser identity keeps its chunk ids and
        recipe row apart from the full path; the other families' provisional
        chunks use their own (final) recipes, so their ids carry over."""
        s = self._settings
        return ChunkRecipe(
            chunk_size=s.chunk_size_words,
            overlap=s.chunk_overlap_words,
            splitter=f"{DEFAULT_SPLITTER}:max_tokens={s.chunk_max_tokens}:tier1",
            parser_name=fast_text.TIER1_PARSER_NAME,
            parser_version=fast_text.TIER1_PARSER_VERSION,
        )

    def _family_parser(self, family: str):
        return {
            FAMILY_MAIL: self._mail_parser,
            FAMILY_TEXT: self._text_parser,
            FAMILY_XLSX: self._xlsx_parser,
            FAMILY_PPTX: self._pptx_parser,
        }.get(family, self._parser)

    def tier_context(self, source_id: str) -> tuple[Source, Path, IgnoreRules]:
        """(source, root, ignore rules) for a queue pass over `source_id`;
        also performs the ACTIVE <-> MISSING root-reachability transition."""
        source = self._load_active_source(source_id)
        root = Path(source.path)
        reachable = self._check_root_reachable(source)
        if not reachable:
            raise FileNotFoundError(f"source root unreachable: {source.path}")
        rules = IgnoreRules.for_root(root, getattr(source, "rules_json", None))
        if not getattr(self._settings, "ingest_ignore_enabled", True):
            rules = IgnoreRules()
        return source, root, rules

    def prefetch_paths(self, source_id: str, paths: list[Path]) -> None:
        """Offer upcoming Tier-2 files to the parse pool's look-ahead window."""
        if self._parse_pool is None:
            return
        self._prefetch(source_id, list(paths), 0)

    def reset_parse_pool(self) -> None:
        self._reset_pool()

    @writer_operation("indexing a file (quick pass)")
    def ingest_tier1_path(
        self, source_id: str, path: Path, root: Path, rules: IgnoreRules
    ) -> FileIngestResult:
        """Tier 1: make one file keyword-searchable (TEXT_READY) without
        embeddings. Statuses: "ingested" (provisional chunks written, or a
        READY clone of identical content), "unchanged" (already TEXT_READY or
        READY), "no_fast_path" (scan/image/no text layer: Tier 2 only),
        "deleted"/"skipped" as for `_ingest_path`. The writer lock is held for
        this one file only, so a long queue never starves other writers."""
        try:
            path.resolve().relative_to(root.resolve())
        except ValueError:
            raise ValueError(f"{path} is not inside the source folder") from None
        if not path.is_file():
            if self._supersede_deleted_path(source_id, path):
                return FileIngestResult(path=path, status="deleted")
            return FileIngestResult(path=path, status="skipped")
        if path.suffix.lower() not in DISCOVERABLE_EXTENSIONS or rules.path_ignored(
            path.resolve().relative_to(root.resolve())
        ):
            return FileIngestResult(path=path, status="skipped", skip_reason=_skip_code_for_path(path, rules, root))
        try:
            check_file_signature(path)
        except InvalidFileError:
            return FileIngestResult(path=path, status="skipped", skip_reason=INVALID_FILE)
        except OSError:
            pass
        try:
            return self._ingest_tier1_file(source_id, path)
        except ConverterUnavailable as exc:
            return _result_for_exception(path, exc)

    def _ingest_tier1_file(self, source_id: str, path: Path) -> FileIngestResult:
        suffix = path.suffix.lower()
        self._check_file_size(path)
        self._require_converter(path)
        if suffix in UNSUPPORTED_EXTENSIONS:
            raise UnsupportedFormatError(path)
        family = recipe_family(str(path))
        if family == FAMILY_DOCLING:
            if not fast_text.has_fast_path(path):
                return FileIngestResult(path=path, status="no_fast_path")
            if self._evidence_manager.looks_unchanged(source_id, path):
                return FileIngestResult(path=path, status="unchanged")
            read_digest = self._evidence_manager.store.hash_file(path)[0]
            try:
                parsed = sandbox.parse_fast(path, self._settings.parse_max_pages)
            except fast_text.NoTextLayer:
                return FileIngestResult(path=path, status="no_fast_path")
            recipe = self.tier1_recipe()
        else:
            parsed = None
            recipe = self._recipe_for(family, path)
        if family == FAMILY_TEXT:
            check_file_signature(path)
        parser = self._family_parser(family)
        snapshot = self._mail_parser.snapshot(path) if family == FAMILY_MAIL else None
        before_id = self._chunk_writer.current_version_id(source_id, str(path))
        version = self._evidence_manager.ingest_file(
            source_id, path, parser_name=parser.parser_name,
            parser_version=parser.parser_version, snapshot=snapshot,
        )
        self._drop_superseded_index_entries(before_id, version)
        if version.id == before_id and version.status in (
            VersionStatus.READY, VersionStatus.TEXT_READY
        ):
            return FileIngestResult(path=path, status="unchanged")
        try:
            if family == FAMILY_DOCLING:
                if read_digest != version.content_hash:
                    raise OSError(f"{path.name} changed while it was being read; it will be read again")
                cloned = self._try_clone_duplicate(source_id, path, version)
                if cloned is not None:
                    self._evidence_manager.mark_version_status(version.id, VersionStatus.READY)
                    return FileIngestResult(path=path, status="ingested", chunks_written=cloned)
            else:
                parsed = (
                    self._mail_parser.parse(source_id, path, snapshot=snapshot)
                    if family == FAMILY_MAIL
                    else self._parse_snapshot(
                        version, source_id, path, lambda sid, p: self._parse_file(parser.parse, sid, p))
                )
            units, chunks = self._chunk_family(family, version.id, parsed, recipe)
            self._chunk_writer.ensure_recipe_row(recipe)
            built = self._chunk_writer.build_rows(
                source_id=source_id, evidence_version_id=version.id,
                file_path=str(path), units=units, chunks=chunks, recipe=recipe, provisional=True,
            )
            written = self._chunk_writer.replace_version_content(
                fts=self._index_manager.fts_writer, evidence_version_id=version.id,
                built=built, new_status=VersionStatus.TEXT_READY,
            )
        except Exception as exc:
            self._evidence_manager.mark_version_status(
                version.id, VersionStatus.FAILED, failure_reason=condense_error(exc)
            )
            raise
        return FileIngestResult(
            path=path, status="ingested", chunks_written=written or 0,
            notice=getattr(parsed, "notice", None),
        )

    @writer_operation("deepening a file")
    def ingest_tier2_path(
        self, source_id: str, path: Path, root: Path, rules: IgnoreRules
    ) -> FileIngestResult:
        """Tier 2: the full path (Docling/native parse, chunk recipe,
        embeddings, vectors) for one file. A TEXT_READY version is upgraded in
        place and atomically; any other state is processed exactly as a normal
        one-pass ingest. Writer lock held for this file only."""
        return self._ingest_path(source_id, path, root, rules, missing="skip")

    def note_file_done(self) -> None:
        """Periodic vector compaction between Tier-2 files (as a one-pass
        run does), under the writer lock."""
        with self._writer_lock.hold("maintaining the search index"):
            self._index_manager.note_file_done()

    def finish_source_pass(self, source_id: str, *, changed: bool = True) -> None:
        """End-of-pass repair + maintenance (the same reconcile + vector
        maintenance a one-pass run ends with), under the writer lock."""
        with self._writer_lock.hold("finishing an indexing pass"):
            if changed:
                self._index_manager.reconcile_source(
                    source_id,
                    current_chunk_ids=self._chunk_writer.current_chunk_ids_for_source(source_id),
                    current_version_ids=self._chunk_writer.ready_version_ids_for_source(source_id),
                )
                self._index_manager.maintain()

    # -- recipe drift / re-chunk -------------------------------------------

    def _classify_versions(self, source_id: str) -> tuple[list[RechunkCandidate], int]:
        """Re-chunkable versions of `source_id` plus the count of READY
        versions already on the current recipe.

        Stale = READY version with at least one chunk whose stamped recipe
        ids are not exactly {current recipe id for its parser family} (a
        version whose chunks disagree among themselves is stale; a version
        with zero chunks never is). Re-chunkable = READY-and-stale, or FAILED.
        SUPERSEDED/PENDING versions are never listed. Raises for sources that
        are not ACTIVE/MISSING (revoked etc.).
        """
        self._load_active_source(source_id)
        recipe_ids = self._chunk_writer.chunk_recipe_ids_by_version(source_id)
        with self._session_factory() as session:
            versions = list(
                session.execute(
                    select(EvidenceVersion)
                    .where(
                        EvidenceVersion.source_id == source_id,
                        EvidenceVersion.status.in_([VersionStatus.READY, VersionStatus.FAILED]),
                    )
                    .order_by(EvidenceVersion.file_path, EvidenceVersion.observed_at)
                ).scalars()
            )
        candidates: list[RechunkCandidate] = []
        up_to_date = 0
        for version in versions:
            path = Path(version.file_path or version.content_hash)
            if version.status == VersionStatus.FAILED:
                candidates.append(RechunkCandidate(version.id, path, "failed"))
                continue
            stamped = recipe_ids.get(version.id, set())
            if stamped and stamped not in self._current_recipe_ids(version.file_path):
                candidates.append(RechunkCandidate(version.id, path, "stale"))
            else:
                up_to_date += 1
        return candidates, up_to_date

    def find_stale_versions(self, source_id: str) -> list[RechunkCandidate]:
        """READY versions whose chunks were made with an out-of-date recipe."""
        candidates, _ = self._classify_versions(source_id)
        return [c for c in candidates if c.reason == "stale"]

    def find_rechunk_candidates(self, source_id: str) -> tuple[list[RechunkCandidate], int]:
        return self._classify_versions(source_id)

    @writer_operation("re-preparing a document")
    def rechunk_version(self, source_id: str, candidate: RechunkCandidate) -> FileIngestResult:
        """Re-chunk one version from its STORED original bytes (never the
        live file): PENDING -> parse + chunk with the current recipe ->
        replace chunks/index entries -> READY; any failure leaves FAILED.
        Visual/formula side passes and page images are not touched."""
        with self._session_factory() as session:
            version = session.get(EvidenceVersion, candidate.version_id)
            content_hash = version.content_hash
            file_path = version.file_path
        family = recipe_family(file_path)
        store = self._evidence_manager.store
        original: bytes | None = None
        if not store.exists(content_hash):
            # Reference mode keeps no copy: re-chunk from the live file, but only
            # while it still has exactly the indexed bytes.
            with self._session_factory() as session:
                row = session.get(EvidenceVersion, candidate.version_id)
                size, mtime = row.byte_size, row.source_mtime
            original = read_original_bytes(
                store, content_hash=content_hash, file_path=file_path, byte_size=size, source_mtime=mtime
            )
            if original is None:
                # Nothing has been changed yet: leave the version as it was.
                return FileIngestResult(
                    path=candidate.path,
                    status="failed",
                    error=(
                        "the original is no longer as it was indexed "
                        f"(moved, deleted or changed; reference mode; content hash {content_hash[:12]})"
                        if store.is_reference(content_hash)
                        else f"stored original is missing from the evidence store (content hash {content_hash[:12]})"
                    ),
                )
        self._evidence_manager.mark_version_status(candidate.version_id, VersionStatus.PENDING)
        try:
            with tempfile.TemporaryDirectory(prefix="docket-rechunk-") as tmp:
                # Keep the original basename: the xlsx context derives the
                # fiscal-year label from the file name stem.
                tmp_path = Path(tmp) / candidate.path.name
                tmp_path.write_bytes(original if original is not None else store.get(content_hash))
                parsed = self._parse_for_family(family, source_id, tmp_path)
            records = self._chunk_and_index_version(family, source_id, candidate.version_id, parsed)
        except Exception as exc:  # noqa: BLE001
            self._evidence_manager.mark_version_status(
                candidate.version_id, VersionStatus.FAILED, failure_reason=condense_error(exc)
            )
            return FileIngestResult(path=candidate.path, status="failed", error=str(exc))
        self._evidence_manager.mark_version_status(candidate.version_id, VersionStatus.READY)
        self._document_hook(candidate.version_id)
        return FileIngestResult(path=candidate.path, status="ingested", chunks_written=len(records),
                                notice=getattr(parsed, "notice", None))

    @writer_operation("re-preparing documents", dry_run=True)
    def rechunk_source(
        self,
        source_id: str,
        *,
        dry_run: bool = False,
        progress: Callable[[int, int, RechunkCandidate], None] | None = None,
        only_stale: bool = False,
        should_stop: Callable[[], bool] | None = None,
    ) -> RechunkReport:
        """Re-chunk the source's candidates. `only_stale` leaves FAILED
        versions alone (library maintenance must not retry a password-
        protected file on every update); `should_stop` is checked before each
        file, and a stopped run still ends with the reconcile pass."""
        candidates, up_to_date = self._classify_versions(source_id)
        if only_stale:
            candidates = [c for c in candidates if c.reason == "stale"]
        report = RechunkReport(source_id=source_id, candidates=candidates, up_to_date=up_to_date)
        if dry_run or not candidates:
            return report
        for index, candidate in enumerate(candidates, start=1):
            if should_stop is not None and should_stop():
                break
            if progress is not None:
                progress(index, len(candidates), candidate)
            report.results.append(self.rechunk_version(source_id, candidate))
        # Same repair pass a normal run ends with: index entries of versions
        # that are no longer READY (a failed re-chunk) must not stay servable.
        self._index_manager.reconcile_source(
            source_id,
            current_chunk_ids=self._chunk_writer.current_chunk_ids_for_source(source_id),
            current_version_ids=self._chunk_writer.ready_version_ids_for_source(source_id),
        )
        return report

    def _finalize_job(
        self, job_id: str, status: IngestionJobStatus, error: str | None, stats: dict
    ) -> None:
        JobFiles(self._session_factory).finish(job_id)
        stats = {**stats, "file_details_version": 1}
        with self._session_factory() as session:
            job = session.get(IngestionJob, job_id)
            job.status = status
            job.finished_at = _utcnow()
            job.error = error
            job.stats_json = json.dumps(stats)
            session.add(job)
            session.commit()

    # -- entrypoints ----------------------------------------------------

    def _supersede_deleted_path(self, source_id: str, path: Path) -> bool:
        """A file that no longer exists: supersede its current version and
        drop its index entries (the same transition prune uses). Returns
        whether there was a version to retire."""
        version_id = self._chunk_writer.current_version_id(source_id, str(path))
        if version_id is None:
            return False
        supersede_and_deindex(self._evidence_manager, self._index_manager, version_id)
        return True

    def _retire_missing(self, source: Source, discovered: list[Path]) -> None:
        """After a full discovery, supersede indexed files that are gone or that discovery now excludes. A file that
        cannot be examined (permissions) is kept, and so is everything when the whole folder looks empty (an unmounted
        mount point)."""
        root = Path(source.path)
        rules = IgnoreRules.for_root(root, getattr(source, "rules_json", None))
        if not getattr(self._settings, "ingest_ignore_enabled", True):
            rules = IgnoreRules()
        with self._session_factory() as session:
            known = set(session.execute(select(EvidenceVersion.file_path).where(
                EvidenceVersion.source_id == source.id, EvidenceVersion.file_path.is_not(None),
                EvidenceVersion.status != VersionStatus.SUPERSEDED)).scalars())
        unseen = known - {str(p) for p in discovered}
        gone, excluded = [], []
        for key in unseen:
            path = Path(key)
            if not path.is_relative_to(root):
                continue
            try:
                path.stat()
            except (FileNotFoundError, NotADirectoryError):
                gone.append(path)
                continue
            except OSError:
                continue
            if (path.suffix.lower() not in DISCOVERABLE_EXTENSIONS or rules.path_ignored(path.relative_to(root))
                    or escapes_root(path, root.resolve())):
                excluded.append(path)
                continue
            try:
                check_file_signature(path)
            except InvalidFileError:
                excluded.append(path)
            except OSError:
                pass
        if not discovered and len(gone) == len(known):
            gone = []
        for path in (*gone, *excluded):
            self._supersede_deleted_path(source.id, path)

    def _ingest_path(
        self,
        source_id: str,
        path: Path,
        root: Path,
        rules: IgnoreRules,
        *,
        missing: str,
    ) -> FileIngestResult:
        try:
            rel = path.resolve().relative_to(root.resolve())
        except ValueError:
            raise ValueError(f"{path} is not inside the source folder") from None
        if not path.is_file():
            if self._supersede_deleted_path(source_id, path):
                return FileIngestResult(path=path, status="deleted")
            if missing == "skip":
                return FileIngestResult(path=path, status="skipped")
            raise FileNotFoundError(f"file not found: {path.name}")
        if (path.suffix.lower() not in DISCOVERABLE_EXTENSIONS or rules.path_ignored(rel)
                or escapes_root(path, root.resolve())):
            self._supersede_deleted_path(source_id, path)
            return FileIngestResult(path=path, status="skipped", skip_reason=_skip_code_for_path(path, rules, root))
        try:
            check_file_signature(path)
        except InvalidFileError:
            self._supersede_deleted_path(source_id, path)  # replaced by bytes that are not this kind of document
            return FileIngestResult(path=path, status="skipped", skip_reason=INVALID_FILE)
        except OSError:
            pass  # unreadable: reported per file by the ingest below
        try:
            return self._ingest_one_file(source_id, path)
        except ConverterUnavailable as exc:
            return _result_for_exception(path, exc)

    @writer_operation("refreshing library files")
    def _run_ingestion_for_paths_impl(
        self,
        source_id: str,
        paths: list[Path],
        progress: Callable[[ProgressEvent], None] | None = None,
        *,
        missing: str = "error",
    ) -> IngestionJobResult:
        """The shared path-level entry: ingest just `paths` (files under the
        source root), whether they are new, changed or deleted.

        Existing files go through the same per-file path as a whole-source
        run, so unchanged content is a cheap hash-and-skip and a previously
        failed file is retried (a success clears its stored failure reason).
        Paths the ignore rules (built-ins, `.docketignore`, the source's
        `rules_json`), the extension list or the signature check would not
        discover are "skipped". A path that no longer exists supersedes its
        current version and deletes its index entries through the same
        transition prune uses ("deleted"); with nothing indexed for it,
        `missing="error"` (Retry) reports a failed result and
        `missing="skip"` (freshness batches) a skipped one. Nothing is
        superseded while the source root itself is unreachable (an unmounted
        drive must not look like a deleted library); the run is then a
        failed job. A path outside the root is a failed result.

        Records one `IngestionJob` row with stats, ends with the same
        whole-source reconcile pass when anything changed, and leaves
        `source_mtime` current on every version it touched (via
        `EvidenceManager.ingest_file`)."""
        source = self._load_active_source(source_id)
        self._chunk_writer.ensure_recipe_row()
        root = Path(source.path)

        with self._session_factory() as session:
            job = IngestionJob(
                source_id=source_id,
                status=IngestionJobStatus.RUNNING,
                started_at=_utcnow(),
                stats_json='{"file_details_version": 1}',
            )
            session.add(job)
            session.commit()
            session.refresh(job)
            job_id = job.id

        def emit(event: ProgressEvent) -> None:
            if progress is None:
                return
            try:
                progress(event)
            except Exception:  # noqa: BLE001
                logger.debug("progress callback raised; ignored", exc_info=True)

        def stats_for(results: list[FileIngestResult]) -> dict:
            return {
                "files_processed": len(results),
                "files_failed": sum(1 for r in results if r.status == "failed"),
                "files_deleted": sum(1 for r in results if r.status == "deleted"),
                "files_skipped": sum(1 for r in results if r.status == "skipped"),
                "chunks_written": sum(r.chunks_written for r in results),
            }

        targets = list(dict.fromkeys(Path(p) for p in paths))
        job_files = JobFiles(self._session_factory)
        job_files.prepare(job_id, targets)
        file_results: list[FileIngestResult] = []
        try:
            if not self._check_root_reachable(source):
                self._finalize_job(
                    job_id,
                    IngestionJobStatus.FAILED,
                    f"source root unreachable: {source.path}",
                    stats_for([]),
                )
                return IngestionJobResult(
                    source_id=source_id,
                    job_id=job_id,
                    status=IngestionJobStatus.FAILED.value,
                    files_processed=0,
                    files_failed=0,
                )
            rules = IgnoreRules.for_root(root, getattr(source, "rules_json", None))
            if not getattr(self._settings, "ingest_ignore_enabled", True):
                rules = IgnoreRules()
            total = len(targets)
            for index, path in enumerate(targets, start=1):
                self._prefetch(source_id, targets, index - 1)
                emit(ProgressEvent("start", index, total, path))
                job_files.update(job_id, path)
                try:
                    result = self._ingest_path(source_id, path, root, rules, missing=missing)
                except Exception as exc:  # noqa: BLE001 -- one bad file must not abort the batch
                    result = _result_for_exception(path, exc)
                file_results.append(result)
                job_files.update(job_id, path, result)
                emit(ProgressEvent("done", index, total, path, result))
                self._index_manager.note_file_done()
            if any(r.status not in ("unchanged", "skipped") for r in file_results):
                self._index_manager.reconcile_source(
                    source_id,
                    current_chunk_ids=self._chunk_writer.current_chunk_ids_for_source(source_id),
                    current_version_ids=self._chunk_writer.ready_version_ids_for_source(source_id),
                )
        except BaseException as exc:
            self._reset_pool()
            self._finalize_job(
                job_id,
                IngestionJobStatus.FAILED,
                "interrupted" if not isinstance(exc, Exception) else str(exc),
                stats_for(file_results),
            )
            raise

        self._reset_pool()
        files_failed = sum(1 for r in file_results if r.status == "failed")
        files_processed = len(file_results)
        error: str | None = None
        if files_processed and files_failed == files_processed:
            job_status, error = IngestionJobStatus.FAILED, "all files failed to ingest"
        elif files_failed:
            job_status = IngestionJobStatus.PARTIAL
        else:
            job_status = IngestionJobStatus.SUCCEEDED
        self._finalize_job(job_id, job_status, error, stats_for(file_results))
        if any(r.status not in ("unchanged", "skipped") for r in file_results):
            # Under the writer lock this operation already holds. Cheap no-op
            # for small libraries (flat scan, nothing to optimize).
            self._index_manager.maintain()
        return IngestionJobResult(
            source_id=source_id,
            job_id=job_id,
            status=job_status.value,
            files_processed=files_processed,
            files_failed=files_failed,
            file_results=file_results,
        )

    @writer_operation("indexing a folder")
    def _run_ingestion_for_source_impl(
        self,
        source_id: str,
        progress: Callable[[ProgressEvent], None] | None = None,
    ) -> IngestionJobResult:
        source = self._load_active_source(source_id)
        self._chunk_writer.ensure_recipe_row()

        with self._session_factory() as session:
            job = IngestionJob(
                source_id=source_id,
                status=IngestionJobStatus.RUNNING,
                started_at=_utcnow(),
                stats_json='{"file_details_version": 1}',
            )
            session.add(job)
            session.commit()
            session.refresh(job)
            job_id = job.id

        def emit(event: ProgressEvent) -> None:
            # A misbehaving callback must never break ingestion.
            if progress is None:
                return
            try:
                progress(event)
            except Exception:  # noqa: BLE001
                logger.debug("progress callback raised; ignored", exc_info=True)

        file_results: list[FileIngestResult] = []
        try:
            if not self._check_root_reachable(source):
                # Root is unreachable: already flipped ACTIVE->MISSING above
                # (or already MISSING) -- this run has nothing to discover,
                # and per section 6 must NOT automatically escalate to
                # TOMBSTONED, so it just reports the run as failed, same as
                # the long-standing "no ingestable files found" case below.
                self._finalize_job(
                    job_id,
                    IngestionJobStatus.FAILED,
                    f"source root unreachable: {source.path}",
                    {"files_processed": 0, "files_failed": 0, "chunks_written": 0},
                )
                return IngestionJobResult(
                    source_id=source_id,
                    job_id=job_id,
                    status=IngestionJobStatus.FAILED.value,
                    files_processed=0,
                    files_failed=0,
                    file_results=[],
                )

            discovery = self._discover(
                Path(source.path), getattr(source, "rules_json", None)
            )
            files = list(dict.fromkeys(discovery.files))
            job_files = JobFiles(self._session_factory)
            job_files.prepare(job_id, files)
            discovered_skips = [(p, UNSUPPORTED_TYPE) for p in discovery.unsupported] + [
                (p, INVALID_FILE) for p in discovery.invalid
            ]
            job_files.record_skipped(job_id, discovered_skips)
            total = len(files)
            for index, path in enumerate(files, start=1):
                self._prefetch(source_id, files, index - 1)
                emit(ProgressEvent("start", index, total, path))
                job_files.update(job_id, path)
                try:
                    result = self._ingest_one_file(source_id, path)
                except Exception as exc:  # noqa: BLE001 -- one bad file must not abort the batch
                    result = _result_for_exception(path, exc)
                file_results.append(result)
                job_files.update(job_id, path, result)
                emit(ProgressEvent("done", index, total, path, result))
                self._index_manager.note_file_done()

            self._retire_missing(source, files)

            # Single end-of-run reconcile pass -- see module docstring for why
            # this must be whole-source, not per-file.
            current_chunk_ids = self._chunk_writer.current_chunk_ids_for_source(source_id)
            self._index_manager.reconcile_source(
                source_id,
                current_chunk_ids=current_chunk_ids,
                current_version_ids=self._chunk_writer.ready_version_ids_for_source(source_id),
            )
        except BaseException as exc:
            self._reset_pool()
            # Interrupted (Ctrl-C etc.): don't leave the job row RUNNING forever.
            self._finalize_job(
                job_id,
                IngestionJobStatus.FAILED,
                "interrupted" if not isinstance(exc, Exception) else str(exc),
                {
                    "files_processed": len(file_results),
                    "files_failed": sum(1 for r in file_results if r.status == "failed"),
                    "chunks_written": sum(r.chunks_written for r in file_results),
                },
            )
            raise

        self._reset_pool()
        files_failed = sum(1 for r in file_results if r.status == "failed")
        files_processed = len(file_results)

        error: str | None = None
        if files_processed == 0:
            # No ingestable files found under the source's path. Treated as
            # FAILED rather than a vacuous SUCCEEDED: this almost always
            # means a misconfigured source (empty/wrong folder, or a folder
            # containing only unsupported file types) that the operator
            # should notice, not a quietly-successful no-op.
            job_status = IngestionJobStatus.FAILED
            error = f"no ingestable files found under {source.path}"
        elif files_failed == 0:
            job_status = IngestionJobStatus.SUCCEEDED
        elif files_failed == files_processed:
            job_status = IngestionJobStatus.FAILED
            error = "all files failed to ingest"
        else:
            job_status = IngestionJobStatus.PARTIAL

        root_path = Path(source.path)
        skipped_files = [
            SkippedFile(relative_path(p, root_path), code) for p, code in discovered_skips
        ] + [
            SkippedFile(relative_path(r.path, root_path), r.skip_reason)
            for r in file_results
            if r.skip_reason and r.status in ("skipped", "failed")
        ]
        skipped_by_reason = count_by_reason(skipped_files)
        if discovery.unsupported_other:
            skipped_by_reason[UNSUPPORTED_OTHER] = discovery.unsupported_other
        if discovery.files_skipped:
            skipped_by_reason[IGNORED] = discovery.files_skipped
        stats = {
            "files_processed": files_processed,
            "files_failed": files_failed,
            "chunks_written": sum(r.chunks_written for r in file_results),
            "skipped_counts": skipped_by_reason,
        }

        self._finalize_job(job_id, job_status, error, stats)
        if any(r.status not in ("unchanged", "skipped") for r in file_results):
            # Under the writer lock this operation already holds. Cheap no-op
            # for small libraries (flat scan, nothing to optimize).
            self._index_manager.maintain()

        return IngestionJobResult(
            source_id=source_id,
            job_id=job_id,
            status=job_status.value,
            files_processed=files_processed,
            files_failed=files_failed,
            file_results=file_results,
            dirs_skipped=discovery.dirs_skipped,
            files_skipped=discovery.files_skipped,
            invalid_skipped=discovery.invalid_skipped,
            skipped_by_reason=skipped_by_reason,
            skipped_files=skipped_files,
        )
