"""Builds the runtime dependency graph (engine, session_factory, store,
gateway, index writers, parser, pipeline, ...) for the CLI, from
`docket.core.config.Settings`.

Two deliberate choices:

1. `AppContext.__init__` constructs its own fresh `Settings()` instance
   instead of importing the process-wide `docket.core.config.settings` singleton.
   The singleton is built once, at first import of `docket.config` -- if
   that happens to occur before a caller sets `DOCKET_DATA_DIR` (e.g. a test
   harness that `monkeypatch.setenv`s it right before invoking the CLI, or
   simply because some other module imported `docket.config` earlier in the
   process), the singleton would silently keep pointing at the default data
   dir. Building `Settings()` fresh here means every CLI invocation re-reads
   the environment, so `DOCKET_DATA_DIR` always takes effect regardless of
   import order.
2. Everything heavier than "read settings and open a SQLite engine" is
   built lazily (`functools.cached_property`) and only on first access.
   `DoclingParser()` in particular loads layout/OCR/table models on
   construction (multi-second cost) -- commands that never touch parsing
   (`sources add`, `sources list`) must not pay for it.
"""

from __future__ import annotations

import os

import contextlib

import importlib.resources as resources
import sqlite3
import sys
import time
from functools import cached_property
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import Engine
from sqlalchemy.orm import sessionmaker

from docket.core.config import Settings, settings
from docket.core.db.engine import get_engine, get_session_factory
from docket.knowledge.evidence.manager import EvidenceManager
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.manager import IndexManager
from docket.knowledge.index.manifest import IndexManifestGuard
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.knowledge.index.visual_index import LancePageIndexWriter
from docket.inference.providers.gateway import OllamaGateway
from docket.documents.ingestion.pipeline import IngestionPipeline
from docket.documents.parsing.docling_wrapper import DoclingParser
from docket.documents.parsing.tokens import get_token_counter
from docket.documents.parsing.recipes import ChunkRecipe, docling_recipe
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.knowledge.sources.manager import SourceManager
from docket.knowledge.sources.readiness import ReadinessService
from docket.knowledge.sources.maintenance import LibraryMaintenance
from docket.knowledge.sources.prune import SourcePruneService
from docket.knowledge.sources.purge import SourcePurgeService

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    # Running as a PyInstaller-frozen binary: `__file__`-based nesting no
    # longer matches the editable-install source layout below (the frozen
    # bundle has no `src/` prefix, so `parents[3]` would overshoot outside
    # the bundle entirely -- confirmed empirically during a de-risking
    # spike). `sys._MEIPASS` is the bundle's extraction root, and the
    # sidecar's `.spec` bundles `alembic.ini` and the migrations folder at
    # the same relative paths this module expects from REPO_ROOT in dev
    # (REPO_ROOT/alembic.ini, REPO_ROOT/src/docket/db/migrations) -- see
    # archive/desktop-tauri/sidecar/app-sidecar-*.spec's `datas`.
    REPO_ROOT: Path | None = Path(sys._MEIPASS)  # type: ignore[attr-defined]
else:
    # Not a frozen build. `__file__`-based ancestor-climbing (e.g.
    # `parents[3]`) only ever pointed at a real project directory for an
    # *editable* dev install, where `__file__` resolves to
    # `backend/src/docket/cli/context.py` on disk. A normal `pip`/`pipx`
    # install builds a real wheel, which flattens `src/docket` into a
    # top-level `docket` package inside `site-packages` with no
    # `backend/`-equivalent ancestor at all -- there is nothing to climb to.
    # `importlib.resources` is the standard way to locate packaged data
    # (the `db/migrations` tree under this package) regardless of whether
    # the install is editable or a real wheel, so it replaces REPO_ROOT
    # entirely for this branch.
    REPO_ROOT = None


SNAPSHOT_DIR = "schema-backups"
SNAPSHOT_KEEP = 2
SNAPSHOT_DAYS = 14


def _alembic_config(sqlite_path: Path) -> Config:
    if REPO_ROOT is not None:
        # Frozen (PyInstaller) case: alembic.ini/migrations are bundled at
        # sys._MEIPASS-relative paths by archive/desktop-tauri/sidecar/app-sidecar-*.spec's
        # `datas` -- see that file.
        config = Config(str(REPO_ROOT / "alembic.ini"))
        config.set_main_option(
            "script_location",
            str(REPO_ROOT / "src" / "docket" / "core" / "db" / "migrations"),
        )
    else:
        # Editable or real pip/pipx install: importlib.resources finds the
        # packaged migrations directory regardless of install type, no
        # REPO_ROOT-relative alembic.ini file lookup needed. (backend/alembic.ini
        # still exists on disk for running `alembic` directly from a checkout
        # during schema development, but the CLI's own runtime path no longer
        # depends on finding it.)
        config = Config()
        migrations_dir = resources.files("docket.core.db") / "migrations"
        config.set_main_option("script_location", str(migrations_dir))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{sqlite_path}")
    return config


def ensure_schema(sqlite_path: Path) -> None:
    """Run Alembic migrations up to `head`, every CLI invocation.

    Public (used by `AppContext.__init__` and by `AppContext.for_testing`,
    which builds a context rooted at an explicit data dir without going
    through the real constructor -- see that classmethod's docstring).

    `alembic upgrade head` is a no-op (a fast read of the `alembic_version`
    table) when already current, so this is cheap for the common case and
    means a schema change (like 0003's FTS5 retokenization) actually reaches
    an existing user's DB on their next command, not just a fresh install.
    Previously this only ran when the DB file didn't exist yet, which left
    existing installs permanently on whatever schema they were created with
    unless someone ran `alembic upgrade head` by hand.
    """
    with _schema_lock(sqlite_path):
        config = _alembic_config(sqlite_path)
        snapshot_before_upgrade(sqlite_path, config)
        command.upgrade(config, "head")


def snapshot_before_upgrade(sqlite_path: Path, config: Config) -> Path | None:
    """A verified copy of an older database, taken before it is migrated. Returns it, or None when none was needed.

    Only the database is copied: migrations change nothing else. If the copy cannot be made the library is not upgraded."""
    folder = sqlite_path.parent / SNAPSHOT_DIR
    _expire_snapshots(folder)
    if not sqlite_path.is_file() or sqlite_path.stat().st_size == 0:
        return None
    uri = sqlite_path.resolve().as_uri() + "?mode=ro"
    with contextlib.closing(sqlite3.connect(uri, uri=True, timeout=30)) as source:
        if not source.execute("SELECT 1 FROM sqlite_master WHERE name = 'alembic_version'").fetchone():
            return None
        row = source.execute("SELECT version_num FROM alembic_version").fetchone()
        scripts = ScriptDirectory.from_config(config)
        # A revision this version does not know is left for the upgrade itself to refuse.
        if row is None or row[0] == scripts.get_current_head() or row[0] not in {r.revision for r in scripts.walk_revisions()}:
            return None
        folder.mkdir(mode=0o700, exist_ok=True)
        folder.chmod(0o700)
        target = folder / f"docket-{row[0]}-{time.strftime('%Y%m%dT%H%M%SZ', time.gmtime())}.sqlite3"
        part = target.with_suffix(".part")
        part.unlink(missing_ok=True)
        try:
            part.touch(mode=0o600)
            with contextlib.closing(sqlite3.connect(part)) as copied:
                source.backup(copied)
                if copied.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
                    raise RuntimeError("the copy failed its integrity check")
            part.replace(target)
        except (OSError, sqlite3.Error, RuntimeError) as exc:
            part.unlink(missing_ok=True)
            raise RuntimeError(
                f"This library needs upgrading, but a copy of its database could not be saved first ({exc}). "
                "Nothing was changed. Free some disk space, or check the folder's permissions, and start again."
            ) from exc
    for old in sorted(folder.glob("docket-*.sqlite3"), key=lambda p: p.stat().st_mtime)[:-SNAPSHOT_KEEP]:
        old.unlink(missing_ok=True)
    print(
        f"docket: upgrading the library. The database as it was is kept at {target} for {SNAPSHOT_DAYS} days; to go back, "
        "stop Docket, copy that file over docket.sqlite3 and run the older version.",
        file=sys.stderr,
    )
    return target


def _expire_snapshots(folder: Path) -> None:
    """Old copies hold document text, so they do not stay for ever."""
    if folder.is_dir():
        for path in folder.glob("docket-*"):
            with contextlib.suppress(OSError):
                if time.time() - path.stat().st_mtime > SNAPSHOT_DAYS * 86400:
                    path.unlink()


@contextlib.contextmanager
def _schema_lock(sqlite_path: Path):
    """One migration at a time per library, across processes.

    The daemon's worker and the import subprocess both open a brand-new library at about the same moment; two
    `alembic upgrade head` runs racing on an empty database can each try to add the same column and one crashes
    ("duplicate column name"). An exclusive advisory lock on a file next to the database makes the second run wait
    and then find the schema current. Where file locks are unavailable the migration runs unguarded, as before."""
    try:
        import fcntl
    except ImportError:  # pragma: no cover - not POSIX
        yield
        return
    path = Path(str(sqlite_path) + ".migrate.lock")
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            yield
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


class AppContext:
    """Holds the wired-up dependencies for one CLI invocation."""

    def __init__(self) -> None:
        self.settings = Settings()
        self.settings.ensure_data_dirs()
        ensure_schema(self.settings.sqlite_path)
        self.engine: Engine = get_engine(self.settings.sqlite_path)
        self.session_factory: sessionmaker = get_session_factory(self.engine)

    @classmethod
    def for_testing(
        cls,
        *,
        data_dir: Path,
        gateway: Any | None = None,
        parser: Any | None = None,
    ) -> "AppContext":
        """Builds an `AppContext` rooted at an explicit `data_dir`, with an
        optional injected gateway/parser standing in for the real
        `OllamaGateway`/`DoclingParser` -- the public seam `eval/runner.py`'s
        `EvalRunner` (and tests) use instead of subclassing `AppContext` and
        reaching into its private `_ensure_schema`.

        Unlike the normal constructor, this never constructs its own
        `Settings()` (which always re-reads the environment -- see the
        module docstring's choice 1); `data_dir` is the only source of truth
        for where this context's SQLite DB, evidence store, and LanceDB
        tables live, so a caller (a test, the eval harness) never touches
        real user data or `DOCKET_DATA_DIR` regardless of environment.

        When `gateway` exposes a `.gen_model` (directly, or via an `.inner`
        attribute, as `eval/runner.py`'s `RecordingGateway` wrapper does),
        that model name is also used for `Settings.gen_model`, so a caller
        that swaps in a fake/recording gateway for one model doesn't end up
        with `AppContext.settings` silently still naming a different one.
        """
        context = cls.__new__(cls)
        inner = getattr(gateway, "inner", gateway)
        context.settings = Settings(
            data_dir=data_dir, gen_model=getattr(inner, "gen_model", settings.gen_model)
        )
        context.settings.ensure_data_dirs()
        ensure_schema(context.settings.sqlite_path)
        context.engine = get_engine(context.settings.sqlite_path)
        context.session_factory = get_session_factory(context.engine)
        # `cached_property` stores into the instance dict on first access,
        # so pre-seeding it here replaces the default
        # OllamaGateway/DoclingParser construction with the caller's stand-ins.
        if gateway is not None:
            context.__dict__["gateway"] = gateway
        if parser is not None:
            context.__dict__["parser"] = parser
            # An injected parser (tests, eval) is used in-process: the pool
            # would build real Docling workers and bypass it.
            context.__dict__["parse_pool"] = None
        return context

    @cached_property
    def query_reader(self) -> "AppContext":
        """A separate SQLite reader role. Startup/removal keep this context's writer.

        Do not copy cached services: they may hold the writer's session factory.
        The query reader never runs migrations or resumes lifecycle mutations.
        """
        from docket.core.db.engine import get_readonly_engine

        reader = AppContext.__new__(AppContext)
        reader.settings = self.settings
        reader.engine = get_readonly_engine(self.settings.sqlite_path)
        reader.session_factory = get_session_factory(reader.engine)
        if "gateway" in self.__dict__:
            reader.__dict__["gateway"] = self.__dict__["gateway"]
        return reader

    @cached_property
    def store(self) -> ContentAddressedStore:
        return ContentAddressedStore(self.settings.evidence_store_path)

    @cached_property
    def evidence_manager(self) -> EvidenceManager:
        return EvidenceManager(
            self.store, self.session_factory, reference_mode=self.settings.reference_mode
        )

    @cached_property
    def parser(self) -> DoclingParser:
        return DoclingParser(
            generate_page_images=self.settings.page_images_needed,
            max_pages=self.settings.parse_max_pages,
            skip_ocr_with_text_layer=self.settings.pdf_skip_ocr_with_text_layer,
            repair_pdf_tables=self.settings.pdf_table_repair,
            capture_structure=self.settings.structured_evidence,
            format_marks=self.settings.pdf_format_marks,
            native_structure=self.settings.native_document_chunking,
        )

    @cached_property
    def parse_pool(self):
        """Isolated Docling parse processes with a per-file deadline, one or more (`DOCKET_PARSE_WORKERS`);
        `None` (in-process, no deadline) only when that is 0."""
        if self.settings.parse_workers < 1:
            return None
        from functools import partial

        from docket.documents.ingestion.parse_pool import ParsePool

        return ParsePool(
            partial(
                DoclingParser,
                generate_page_images=self.settings.page_images_needed,
                max_pages=self.settings.parse_max_pages,
                skip_ocr_with_text_layer=self.settings.pdf_skip_ocr_with_text_layer,
                repair_pdf_tables=self.settings.pdf_table_repair,
                capture_structure=self.settings.structured_evidence,
                format_marks=self.settings.pdf_format_marks,
                native_structure=self.settings.native_document_chunking,
            ),
            workers=self.settings.parse_workers,
            timeout_s=self.settings.parse_timeout_s,
        )

    @cached_property
    def gateway(self) -> OllamaGateway:
        from docket.inference.providers.gateway import make_gateway

        return make_gateway(self.settings)

    @cached_property
    def fts_writer(self) -> FtsIndexWriter:
        return FtsIndexWriter(self.engine)

    @cached_property
    def vector_writer(self) -> LanceIndexWriter:
        return LanceIndexWriter(self.settings.lancedb_path, engine=self.engine)

    @cached_property
    def visual_index_writer(self) -> LancePageIndexWriter:
        return LancePageIndexWriter(self.settings.lancedb_path)

    @property
    def page_table_for_query(self):
        """The `pages` LanceDB table to pass into `hybrid_search`'s
        `page_table` parameter for a query, or `None`.

        Mirrors `vector_writer.table`'s "open on read" shape, but gated
        behind `settings.visual_index_enabled` on top: when the flag is
        False (the default), this returns `None` *without ever accessing*
        `self.visual_index_writer` -- so the `LancePageIndexWriter` is never
        constructed and the `pages` LanceDB table is never opened/queried
        for an install that hasn't turned this on. Both real query call
        sites (`cli/main.py`'s `query` command and `query_service` below, which
        the worker uses) go through this property rather than
        duplicating the gating check inline.
        """
        if not self.settings.visual_index_enabled:
            return None
        return self.visual_index_writer.table

    @cached_property
    def index_manifest_guard(self) -> IndexManifestGuard:
        return IndexManifestGuard(
            self.settings.index_manifest_path,
            self.settings.embed_model,
            lambda: [
                self.vector_writer.vector_dimension(),
                self.visual_index_writer.vector_dimension(),
            ],
            tokenizer_name=lambda: get_token_counter().name,
            embed_digest=lambda: self.embed_digest,
        )

    @cached_property
    def embed_digest(self) -> str | None:
        """The model server's digest of the embedding model: Ollama only, `None` where it cannot be had."""
        if self.settings.inference_provider != "ollama":
            return None
        from docket.inference.models.manager import ollama_models

        models, _ = ollama_models(os.environ)
        name = str(self.settings.embed_model)
        held = models or {}
        return held.get(name) or held.get(f"{name}:latest") or None

    @cached_property
    def index_manager(self) -> IndexManager:
        return IndexManager(
            self.fts_writer,
            self.vector_writer,
            self.gateway,
            self.visual_index_writer,
            manifest_guard=self.index_manifest_guard,
            embed_batch_size=self.settings.embed_batch_size,
        )

    @cached_property
    def chunk_recipe(self) -> ChunkRecipe:
        """The Docling text-path recipe (xlsx/pptx get their own: the
        pipeline derives them from the settings and parser versions)."""
        return docling_recipe(
            self.settings, self.parser.parser_name, self.parser.parser_version
        )

    @cached_property
    def source_manager(self) -> SourceManager:
        return SourceManager(self.session_factory, settings=self.settings)

    @cached_property
    def readiness(self) -> ReadinessService:
        return ReadinessService(self.session_factory)

    @cached_property
    def resolver(self) -> EvidenceResolver:
        return EvidenceResolver(self.session_factory)

    @cached_property
    def pipeline(self) -> IngestionPipeline:
        return IngestionPipeline(
            session_factory=self.session_factory,
            evidence_manager=self.evidence_manager,
            parser=self.parser,
            index_manager=self.index_manager,
            chunk_recipe=self.chunk_recipe,
            gateway=self.gateway,
            visual_index_writer=self.visual_index_writer,
            settings=self.settings,
            source_manager=self.source_manager,
            manifest_guard=self.index_manifest_guard,
            parse_pool=self.parse_pool,
        )

    @cached_property
    def ingest_queue(self):
        from docket.documents.ingestion.queue import IngestQueue, QueuePolicy

        return IngestQueue(self.session_factory, QueuePolicy.from_settings(self.settings))

    def tiered_indexer(self, **kwargs):
        """A `TieredIndexer` over this context's pipeline and persisted queue.
        `pause` / `should_stop` / `progress` hook an interface's pause gate,
        stop request and progress display in."""
        from docket.documents.ingestion.tiered import TieredIndexer

        return TieredIndexer(pipeline=self.pipeline, queue=self.ingest_queue, **kwargs)

    @cached_property
    def prune_service(self) -> SourcePruneService:
        return SourcePruneService(
            self.session_factory,
            self.evidence_manager,
            self.index_manager,
            enabled=self.settings.ingest_ignore_enabled,
        )

    @cached_property
    def maintenance(self) -> LibraryMaintenance:
        """Self-maintenance over the existing services. The pipeline (and so
        the document parser) is only built when a plan or run needs it."""

        def reindex() -> Any:
            from docket.knowledge.index.reindex import reindex as run_reindex

            return run_reindex(
                engine=self.engine,
                db_path=self.settings.lancedb_path,
                gateway=self.gateway,
                manifest_path=self.settings.index_manifest_path,
                embed_model=self.settings.embed_model,
                batch_size=self.settings.embed_batch_size,
                tokenizer=get_token_counter().name,
                embed_digest=self.embed_digest,
            )

        return LibraryMaintenance(
            session_factory=self.session_factory,
            source_manager=self.source_manager,
            prune_service=self.prune_service,
            pipeline=lambda: self.pipeline,
            reindex=reindex,
            manifest_path=self.settings.index_manifest_path,
            embed_model=str(self.settings.embed_model),
        )

    @cached_property
    def purge_service(self) -> SourcePurgeService:
        return SourcePurgeService(
            self.session_factory, self.store, index_manager=self.index_manager
        )


def query_service(context: Any, table: Any) -> Any:
    """The `QueryService` over an open context, as the worker and `docket query` build it."""
    from docket.intelligence.query.service import QueryService

    # `None` (without ever opening the `pages` LanceDB table) unless
    # `settings.visual_index_enabled` is True -- see `AppContext.page_table_for_query`.
    return QueryService(
        engine=context.engine,
        table=table,
        gateway=context.gateway,
        resolver=context.resolver,
        settings=context.settings,
        page_table=context.page_table_for_query,
        manifest_guard=context.index_manifest_guard,
    )


def build_context() -> AppContext:
    return AppContext()
