import logging
import os
from pathlib import Path

from typing import Literal, Mapping

from pydantic import Field, field_validator
from pydantic_settings import BaseSettings, PydanticBaseSettingsSource, SettingsConfigDict

#: The models used when nothing chooses others. The one definition of them in Python.
DEFAULT_GEN_MODEL = "qwen3.5:9b-q4_K_M"
DEFAULT_EMBED_MODEL = "qwen3-embedding:0.6b"
REASONING_LEVELS = ("auto", "off", "low", "medium", "high")

#: The keys read from the settings file (`<config>/docket/provider.env`); any other line is ignored.
PROVIDER_FILE_KEYS = frozenset({
    "OLLAMA_HOST", "DOCKET_INFERENCE_HOST", "DOCKET_INFERENCE_PROVIDER", "DOCKET_GEN_MODEL", "DOCKET_EMBED_MODEL", "DOCKET_REASONING",
    "DOCKET_ALLOW_REMOTE_INFERENCE", "DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE", "DOCKET_ALLOW_REMOTE_PLANNER",
    "DOCKET_INFERENCE_AUTH_ENV", "DOCKET_INFERENCE_AUTH_FILE",
})


def provider_file(environ: Mapping[str, str] | None = None) -> Path | None:
    """The settings file: `DOCKET_CONFIG_FILE`, else `<config>/docket/provider.env`. None when isolated without a named file,
    or when the environment names no home."""
    env = os.environ if environ is None else environ
    if env.get("DOCKET_CONFIG_FILE"):
        return Path(env["DOCKET_CONFIG_FILE"])
    if env.get("DOCKET_ISOLATED") == "1":
        return None
    base = env.get("XDG_CONFIG_HOME") or (os.path.join(env["HOME"], ".config") if env.get("HOME") else "")
    return Path(base) / "docket" / "provider.env" if base else None


def provider_file_values(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    """`KEY=VALUE` lines of the settings file: parsed, never executed, allow-listed keys only, empty values dropped."""
    path = provider_file(environ)
    try:
        if path is None or not path.is_file():
            return {}
        text = path.read_text(encoding="utf-8")
    except (OSError, ValueError):
        return {}
    out: dict[str, str] = {}
    for line in text.splitlines():
        key, found, value = line.partition("=")
        value = value.strip().strip('"')
        if found and key in PROVIDER_FILE_KEYS and value:
            out[key] = value
    return out


def effective_env(environ: Mapping[str, str] | None = None) -> Mapping[str, str]:
    """The environment with the settings file under it: a variable already set (non-empty) wins over the file."""
    env = os.environ if environ is None else environ
    under = {k: v for k, v in provider_file_values(env).items() if not env.get(k)}
    return {**env, **under} if under else env


#: Memory a PDF parse worker can need on a long document, and what to leave for
#: the rest of the import.
PARSE_WORKER_BYTES = 9 * 2**29  # 4.5 GiB
PARSE_RESERVE_BYTES = 2 * 2**30


def available_memory_bytes(
    meminfo: Path = Path("/proc/meminfo"), cgroup: Path = Path("/sys/fs/cgroup")
) -> int | None:
    """Memory this process can still use: the system's available memory, or less
    under a cgroup limit. `None` when neither can be read (not Linux)."""
    found: list[int] = []
    try:
        for line in Path(meminfo).read_text().splitlines():
            if line.startswith("MemAvailable:"):
                found.append(int(line.split()[1]) * 1024)
    except (OSError, ValueError, IndexError):
        pass
    try:
        limit = (Path(cgroup) / "memory.max").read_text().strip()
        if limit != "max":
            used = int((Path(cgroup) / "memory.current").read_text())
            stat = dict(
                line.split() for line in (Path(cgroup) / "memory.stat").read_text().splitlines()
            )
            # File cache that can be dropped is not really in use.
            found.append(int(limit) - used + int(stat.get("inactive_file", 0)))
    except (OSError, ValueError):
        pass
    return max(0, min(found)) if found else None


def default_parse_workers() -> int:
    """Up to 4 parse workers by processor count, fewer when memory is short: four
    workers on long PDFs were killed for lack of memory under a 10 GiB limit."""
    by_cpu = max(1, min(4, (os.cpu_count() or 4) // 4))
    free = available_memory_bytes()
    if free is None:
        return by_cpu
    return max(1, min(by_cpu, (free - PARSE_RESERVE_BYTES) // PARSE_WORKER_BYTES))


def default_data_dir() -> Path:
    """The library used when ``DOCKET_DATA_DIR`` is not set.

    ``./docket start`` records the library its window opened in ``<config>/docket/library``, so the ``docket``
    command works on the same one. Without that record (or when the folder is gone) it is the standard place."""
    config = os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config"
    try:
        named = Path((Path(config) / "docket" / "library").read_text(encoding="utf-8").strip())
    except (OSError, ValueError):
        named = None
    if named is not None and named.is_absolute() and named.is_dir():
        return named
    return Path.home() / ".local" / "share" / "docket"


def _make_private(folder: Path) -> None:
    """Refuse a library folder owned by someone else; take away group and other access from our own."""
    if not hasattr(os, "getuid"):
        return
    info = folder.stat()
    if info.st_uid != os.getuid():
        raise PermissionError(f"The data directory {folder} belongs to another user; choose a folder of your own.")
    if info.st_mode & 0o077:
        folder.chmod(info.st_mode & 0o700)


class _ProviderFileSource(PydanticBaseSettingsSource):
    """The settings file, for the fields the environment leaves unset or empty."""

    def get_field_value(self, field, field_name):  # pragma: no cover - `__call__` is overridden
        return None, field_name, False

    def __call__(self) -> dict:
        out = {}
        for key, value in provider_file_values().items():
            name = key.removeprefix("DOCKET_").lower()
            if key.startswith("DOCKET_") and name in self.settings_cls.model_fields and not os.environ.get(key):
                out[name] = value
        return out


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="DOCKET_", env_ignore_empty=True)

    @classmethod
    def settings_customise_sources(cls, settings_cls, init_settings, env_settings, dotenv_settings, file_secret_settings):
        return init_settings, _ProviderFileSource(settings_cls), env_settings

    data_dir: Path = Field(default_factory=default_data_dir)
    # Explicit local opt-in. No capture, export, logging or training happens automatically.
    feedback_enabled: bool = False

    gen_model: str = DEFAULT_GEN_MODEL
    embed_model: str = DEFAULT_EMBED_MODEL
    # How much the model reasons (docket.inference.providers.capabilities). `auto` and `off` ask for none (the lowest level
    # from a model that cannot be switched off). A call that asks for no reasoning itself never gets more than that.
    reasoning: Literal["auto", "off", "low", "medium", "high"] = "auto"

    @field_validator("reasoning", mode="before")
    @classmethod
    def _reasoning_level(cls, value: object) -> object:
        """A hand-edited file must not stop every command: an unknown word is reported and read as `auto`."""
        if not isinstance(value, str):
            return value
        text = value.strip().lower()
        if text and text not in REASONING_LEVELS:
            logging.getLogger(__name__).warning("unknown reasoning level %r: using auto", value)
        return text if text in REASONING_LEVELS else "auto"

    @field_validator("gen_model", "embed_model", mode="before")
    @classmethod
    def _model_id_is_real(cls, value: object, info) -> object:
        """A blank value is no value (an empty environment variable is not a source): the default stands. A placeholder such as
        "null" or "none" (for example a JSON null exported as text) or an id with spaces is refused when the settings load, not
        when the first request fails."""
        if not isinstance(value, str):
            return value
        text = value.strip()
        if not text:
            return cls.model_fields[info.field_name].default
        if text.lower() in {"null", "none", "nil", "undefined", "nan"} or any(c.isspace() for c in text):
            raise ValueError(f"not a model id: {value!r}")
        return text
    # Model provider (docket.inference.providers.provider). Local by default: a host that is not this machine is refused unless
    # `allow_remote_inference` is on. A bearer token is never a setting: name the environment variable or the file that holds it.
    inference_provider: str = "ollama"        # "ollama" or "openai_compatible"
    inference_host: str = ""                  # base URL; empty means OLLAMA_HOST, then http://127.0.0.1:11434
    inference_auth_env: str = ""              # NAME of the environment variable holding a bearer token
    inference_auth_file: str = ""             # path of a file holding a bearer token (not together with the variable)
    allow_remote_inference: bool = False      # required before documents and queries may go to a host that is not this machine
    # Transient failures only (connection reset or refused, 5xx/408/429, a timeout before any reply): up to this many repeats of a
    # generation request, with a doubling pause. Every repeat is a new request and passes the generation guard like the first.
    # Never for a 4xx, a refused generation, an unreadable reply or a stream that has already produced text. 0 turns it off.
    inference_retries: int = 2
    inference_retry_backoff_seconds: float = 0.5

    @field_validator("inference_provider", mode="before")
    @classmethod
    def _provider_kind(cls, value: object) -> object:
        if isinstance(value, str):
            text = value.strip().lower()
            return text or "ollama"
        return value

    # Vision-language model used to describe page images for the visual
    # retrieval index (checkpoint 2) -- pulled locally and confirmed via
    # `ollama list`. Only ever called when `visual_index_enabled` is True.
    vision_model: str = "qwen2.5vl:7b"

    # Off by default: this checkpoint builds the page-image capture +
    # description + embedding infrastructure, but its retrieval value is
    # unmeasured. Nothing should call the VLM or write to the pages LanceDB
    # table until this is explicitly turned on (checkpoint 3 or a later
    # explicit decision).
    visual_index_enabled: bool = False

    # Page PNGs are ~300 KB/page (34x the raw PDF bytes in the scale
    # measurements) and are only consumed by the visual index and formula
    # transcription. They are generated and stored only when one of those is
    # on, or when this is set explicitly (DOCKET_STORE_PAGE_IMAGES=true).
    store_page_images: bool = False

    # Reference mode (DOCKET_REFERENCE_MODE=true): do not copy every original
    # into the evidence store. Record path, content hash, size and mtime and keep
    # the extracted text/chunks. A moved, deleted or edited file keeps its indexed
    # text but is reported as unavailable/changed, never shown as the indexed
    # version. Off = every original is copied (the default, unchanged behaviour).
    reference_mode: bool = False

    # Parse worker pool (heavy Docling parser only). 1 = sequential, in-process.
    # DOCKET_PARSE_WORKERS / DOCKET_PARSE_TIMEOUT_S / DOCKET_MAX_FILE_BYTES /
    # DOCKET_PARSE_MAX_PAGES (0 = no page cap).
    parse_workers: int = Field(default_factory=default_parse_workers)
    parse_timeout_s: float = 600.0
    max_file_bytes: int = 512 * 1024 * 1024
    parse_max_pages: int = 0
    # Experimental: convert PDFs that already have a text layer with Docling's
    # OCR disabled (DOCKET_PDF_SKIP_OCR_WITH_TEXT_LAYER=true). Off by default.
    pdf_skip_ocr_with_text_layer: bool = False
    # Repair PDF tables the parser returns with misordered cells or without their
    # headings on later pages (env DOCKET_PDF_TABLE_REPAIR=0 disables). Applies
    # when a PDF is read; documents already indexed are never re-read for it.
    pdf_table_repair: bool = True
    # Structured evidence (default on; env DOCKET_STRUCTURED_EVIDENCE=false turns it off):
    # also keep the section, clause and table structure of files read from now
    # on, as separate files in the evidence store. On by default (DOCKET_STRUCTURED_EVIDENCE=false turns it off); chunks,
    # citations and the database are the same either way.
    structured_evidence: bool = True
    # Native document chunking (default off; DOCKET_NATIVE_DOCUMENT_CHUNKING=true turns it on): Word and PDF files are cut
    # into sections, tables and pages from the parser's own document tree (heading hierarchy, table cells and spans, page
    # numbers, boxes) instead of from its Markdown export. Chunks, and so chunk ids, differ from the Markdown path for
    # the same file, so the flag is part of the chunk recipe: files read with it are not mixed with files read without.
    native_document_chunking: bool = False
    # Copy the PDF table rows a question names to the end of the context, say so
    # when such a row was read badly, and check the answer's numbers against it
    # (env DOCKET_TABLE_ROW_GROUNDING=0 disables). Query time only: stored
    # documents are not changed.
    table_row_grounding: bool = True
    # Safety setting, default on (DOCKET_TABLE_ROW_YEARS_NEED_TABLE=false turns it off): a bare calendar year in a question names a table row only when the question also refers
    # to a table. Off, any year found in a PDF table cell names that row (so a prose question that merely dates
    # its fact can be answered with "could not give a reliable answer from this table").
    table_row_years_need_table: bool = True
    # Default on (env DOCKET_PDF_TABLE_CAPTION_CONTEXT=false turns it off): the printed caption of the only table in a
    # section ("TABLE I-A. Selected Indicators ...") is stored as the unit's index context, so the words of the
    # caption match and embed with the table's rows. Chunk text, citations and table cells are unchanged. Applies
    # when a PDF is read; documents already indexed are never re-read for it. At question time the same flag also
    # brings in the table-row chunks of the unit whose caption-only chunk was retrieved, when the question names that
    # table (at most 3 per caption, same version, ids unchanged).
    pdf_table_caption_context: bool = True
    # A retrieved statement/table heading-only chunk brings in the next table body chunk(s) of its unit (<=2 per heading, <=4 total).
    table_heading_body_expansion: bool = False
    # Reuse the parsed units/chunks/vectors of an identical READY file
    # instead of parsing it again (DOCKET_REUSE_DUPLICATE_CONTENT=false disables).
    reuse_duplicate_content: bool = True

    # Tiered indexing queue (docket.documents.ingestion.queue). Files modified
    # within `tier_recent_days` are claimed before older ones (after
    # user-touched folders); a failing file is retried with exponential backoff
    # from `tier_backoff_s` and dead-lettered after `tier_max_attempts`.
    tier_recent_days: float = 14.0
    tier_max_attempts: int = 3
    tier_backoff_s: float = 30.0

    # Discovery ignore rules (hidden folders, virtualenvs, site-packages,
    # node_modules, Office lock files, `.docketignore`). Escape hatch:
    # DOCKET_INGEST_IGNORE_ENABLED=false walks everything, as before.
    ingest_ignore_enabled: bool = True
    # Legacy Office files (.doc/.xls/.ppt/.rtf) are converted with headless
    # LibreOffice (DOCKET_LEGACY_OFFICE_ENABLED=false turns it off,
    # DOCKET_SOFFICE_PATH overrides auto-detection). Without LibreOffice the
    # files are reported as skipped, never failed.
    legacy_office_enabled: bool = True
    soffice_path: str | None = None
    legacy_convert_timeout_s: float = 120.0
    # Snapshot size is a hard limit; count overflow is explicit partial intake.
    mail_max_bytes: int = 64 * 1024 * 1024
    mail_max_messages: int = 1000

    # Off by default, same posture as `visual_index_enabled`: this checkpoint
    # builds the formula-region crop + VLM transcription + storage
    # infrastructure (`docket.documents.parsing.formula_crop`,
    # `FormulaTranscriber.transcribe`), but produces only
    # unverified transcriptions (`EvidenceVersion.formula_transcriptions_json`)
    # -- never promoted into searchable/citable evidence. Nothing should call
    # the VLM for formula regions until this is explicitly turned on, and
    # turning it on is never itself sufficient to make transcriptions
    # citable (see docs/architecture/accuracy-evaluation.md's "Formula evidence and
    # experiments" section -- that requires a separate, later, manually
    # verified decision).
    formula_transcription_enabled: bool = False

    # Ollama's default context window is 4096 tokens when a model file sets
    # none (confirmed via `ollama ps` on qwen3:14b) -- an 8-chunk retrieval
    # prompt is commonly ~2.6-3.2k tokens on its own, before any conversation
    # history or thinking-mode output, so the default risks silent
    # truncation. num_predict is set generously so thinking mode can't
    # exhaust the answer budget before producing a final answer.
    num_ctx: int = 8192
    num_predict: int = 4096

    # Sampling on the answering path (`QueryService` fast path and citation
    # repair), set explicitly so it does not depend on a model's Modelfile.
    # Both defaults were chosen by measurement on the public gold set (qwen3:14b):
    # - Thinking stays ON. Turning it off made a correct, retrieved answer
    #   (RETRY_WAIT transitions) fail 3/3 and a gate-name answer terse and
    #   imprecise, at 0.3-3 s per answer against 8-18 s with thinking. Set
    #   `DOCKET_ANSWER_THINK=false` to trade that accuracy for latency.
    # - Temperature is 0.6, Qwen3's recommended value for thinking mode.
    #   Greedy decoding (0) is discouraged for it and measured worse here
    #   (strict 29/33 vs 31/33, 2 judged failures vs 0).
    # Thinking tokens count against `num_predict`, so keep it generous. Passed
    # per call; other `generate` callers are unaffected.
    answer_temperature: float = 0.6
    # DETERMINISM (default on). Grounded answer synthesis and every evidence-plan call (table plan, compute plan, intent,
    # semantic verification, follow-up rewrite) run at temperature 0 with a fixed seed, so a question over the same evidence
    # gives the same text on the same model build. Four frozen regressions of 45 items showed the temperature-0.6 synthesis
    # route flipping items between runs (and once producing a confident wrong figure); a flipped item cannot be qualified.
    # While on, `answer_temperature` is ignored (it is still the value used when this is off). The earlier measurement that
    # favoured 0.6 (strict 31/33 vs 29/33) was one run of a sampled setting and is within that run-to-run noise.
    # DOCKET_DETERMINISTIC_GENERATION=false restores the old sampling exactly (answer_temperature, no seed).
    deterministic_generation: bool = True
    generation_seed: int = 7
    answer_think: bool = True
    # QUALIFICATION POLICY, DEFAULT ON (env DOCKET_ADAPTIVE_THINKING_ENABLED=false turns it off). Fast-path answers
    # to questions that meet the frozen eligibility rules (`docket.intelligence.query.adaptive`) are generated with
    # thinking off; every other question keeps `answer_think`. Also appends one no-quoting sentence to the system
    # prompt and warns (never rewrites) about quoted text absent from the cited passages. Off = unchanged.
    adaptive_thinking_enabled: bool = True
    # Follow-up query rewrite (Upgrade doc 05 section 5): with history on the
    # fast path, one local-model call turns the latest question into a
    # standalone search query; retrieval then fuses the original and the
    # rewrite. `rewrite_model=None` means the generation model. With thinking
    # on, thinking tokens count against `rewrite_num_predict`.
    # Defaults chosen by measurement (qwen3:14b, follow-up questions + probes):
    # thinking off at temperature 0 gave the same rewrites and the same
    # top-8 recall as temperature 0.6 (0.1-0.6 s per call, longer on a cold
    # model); thinking on cost 3-20 s, returned an EMPTY response at
    # num_predict=128 (thinking tokens consume it), and recalled no more.
    rewrite_enabled: bool = True
    rewrite_model: str | None = None
    rewrite_temperature: float = 0.0
    rewrite_think: bool = False
    rewrite_num_predict: int = 128
    # Query signals (Upgrade doc 05 section 6), each ablatable. Scope: a question
    # that EXPLICITLY names exactly one indexed file searches inside that file
    # only. Ambiguity: a question with no stated period whose evidence spans
    # same-sheet workbooks of different fiscal years is answered per fiscal year
    # and ends by asking which one was meant. Off = previous behaviour exactly.
    query_scope_enabled: bool = True
    query_ambiguity_enabled: bool = True
    # Tokens kept free for the answer when fitting the prompt into `num_ctx`
    # (`QueryService` drops lowest-ranked chunks past `num_ctx - reserve`).
    answer_token_reserve: int = 1024

    # Texts per embedding request (`docket.inference.providers.gateway.embed_texts`).
    embed_batch_size: int = 32

    chunk_size_words: int = 200
    chunk_overlap_words: int = 40

    # Upper bound on tokens per chunk, enforced by every chunker
    # (`docket.documents.parsing.tokens`). Sized for `embed_model`'s context.
    chunk_max_tokens: int = 512
    # Sheet/period context (fiscal-year labels, units from Notes sheets/title
    # rows, month names) stored in each spreadsheet row's `locator_json["context"]`
    # and rendered into the INDEXED text only (doc 05 step 3). Read at chunking
    # time: already-ingested workbooks keep their old locators until their rows
    # are re-chunked (an unchanged file hash makes ingestion skip them), and only
    # then does `docket reindex` pick the context up. Set false to ablate.
    xlsx_period_context_enabled: bool = True
    # Hugging Face tokenizer used to count those tokens; keep it matched to
    # `embed_model` (Ollama `qwen3-embedding:0.6b` is Qwen/Qwen3-Embedding-0.6B).
    # "heuristic" skips the download and uses a character-count estimate.
    embed_tokenizer: str = "Qwen/Qwen3-Embedding-0.6B"

    # Single source of truth for the fused-retrieval result count. Read as
    # each call site's own `top_k` parameter default (`retrieval.hybrid.
    # hybrid_search`, `query.service.QueryService`, `agent.graph.
    # build_investigation_agent`, `agent.tools.make_search_knowledge_tool`,
    # `eval.runner.EvalRunner`/`run_eval`) so a future tuning change can't
    # silently apply to only some of them.
    default_top_k: int = 12

    # Per-leg candidate pool for hybrid retrieval (env DOCKET_RETRIEVAL_POOL_K).
    # `None`: each leg requests `top_k`. Default 30 (send 12). When set, each
    # leg requests this many and the fused list is still cut to `top_k`
    # (experiment E4: pool 30 / send 12 raises all-spans recall).
    retrieval_pool_k: int | None = 30

    # Qwen3-Embedding recommended query format, applied to QUERY embeddings
    # only (documents unchanged, no reindex). Env DOCKET_EMBED_QUERY_INSTRUCT.
    embed_query_instruct: bool = False

    # Identifier follow-up retrieval (env DOCKET_ID_FOLLOWUP=0 disables): ids
    # (BL-102, Clause 4.2, Section 3) named in the question or referenced by top
    # chunks, without their own retrieved chunk, get one exact lexical lookup;
    # up to `id_followup_per_id` extra chunks each, `id_followup_max` in total.
    id_followup: bool = True
    id_followup_per_id: int = 2
    id_followup_max: int = 6

    # Document layer (Step 2). All default off. `documents_build` fills the
    # `documents`/`document_fields` tables during ingestion (also implied by any
    # query flag below). `doc_routing` ("on") restricts chunk search to the
    # top documents when the question names one confidently; `field_lookup`
    # ("on") answers named-contract field questions deterministically from
    # extracted fields; `family_latest` ("on") prefers the latest version of a
    # document family and notes the earlier one. Env: DOCKET_DOC_ROUTING etc.
    documents_build: bool = False
    doc_routing: str = "off"
    doc_routing_top_n: int = 8
    field_lookup: str = "off"
    family_latest: str = "off"
    # KAG-lite (env DOCKET_KAG_SCOPING=on): entity graph built at ingest; when a
    # question names exactly one (or <= 3) documents, clause-focused search runs
    # inside them and is RRF-fused with the global pool (never exclusive).
    kag_scoping: str = "off"
    # EXPERIMENTAL, DEFAULT OFF. M-B1 (env DOCKET_DOC_IDENTITY_ROUTING=on): soft document-identity routing
    # (file name / title / date / party signals over the document layer). Additive scoped
    # retrieval leg fused with the global pool; never exclusive; explicit file scope always
    # wins. Independent of `doc_routing` and `kag_scoping` (KAG-lite stays off unless set separately);
    # no clause retrieval. (M-B2: a question that names an unavailable file next to an available one is now
    # refused with SOURCE_UNAVAILABLE for ANY flag value, see intelligence/query/service.py `_named_source_gap`.)
    # Not for production use until independently validated (see evals/suites/experiments/mb1b_report.md).
    # "first" (EXPERIMENTAL) is identity-first retrieval, separate from "on": when the question names documents the
    # caller may search (title plus party), search only inside them with the names removed from the search query and
    # send each one's party passage; refuse a named document that is absent or ambiguous; for library-wide questions
    # that ask who the parties are, add retrieved documents' party passages. Needs no document layer or re-chunking.
    # See knowledge/documents/identity_first.py.
    doc_identity_routing: str = "off"

    # Re-bracket citation labels the model copied without brackets (env
    # DOCKET_BARE_CITATION_REPAIR=0 disables). Exact-label only; see
    # citations.repair_bare_citations.
    bare_citation_repair: bool = True
    # Citations are compiled by the application (unknown tags removed, unattributed sentences matched to the
    # supplied evidence) instead of asking the model for the whole answer again.
    deterministic_citations: bool = True

    # Deterministic compute stage in the fast path (Upgrade doc 05 section 8
    # candidate move; env DOCKET_COMPUTE_STAGE_ENABLED). When on and the
    # question looks arithmetic/aggregate over retrieved spreadsheet chunks, one
    # short JSON-planning model call names cells and an allow-listed operation,
    # the existing `calculate` tool executes it, and the answering call gets the
    # result as a pinned note. Any failure falls back to the normal path. Off
    # (default) = behaviour is unchanged. The planner never supplies numbers.
    compute_stage_enabled: bool = False
    compute_model: str | None = None  # None = the generation model
    compute_num_predict: int = 384
    compute_max_steps: int = 4

    # Deterministic table operations (default on; env
    # DOCKET_TABLE_QUERY_ENABLED=false turns it off, but with `unified_engine_enabled` on the unified plan decides the route): for a question about a table with
    # structured evidence (see `structured_evidence`), a model proposes one
    # typed operation, code checks and runs it, and the answer is built from the
    # result. Off = the question path has no table route (unless the unified plan or `semantic_recovery_enabled` sends one).
    table_query_enabled: bool = True
    table_query_model: str | None = None  # None = the generation model
    table_query_num_predict: int = 384
    table_query_max_tables: int = 6
    # EXPERIMENTAL, DEFAULT OFF (env DOCKET_TABLE_PERIOD_BINDING=true): month and fiscal-year binding and the
    # actual/budget guard of the table checks (`intelligence/tables/periods.py`).
    table_period_binding: bool = False
    # Evidence-driven integration opt-ins. Disabled independently of the frozen three-flag candidate.
    semantic_recovery_enabled: bool = False
    # One corrective re-plan (one extra generation) after the validator refused a table plan only because its filter values are not
    # in the question; the reason is fed back, the second plan meets every check again. Off by default.
    table_validator_retry: bool = False
    temporal_normalization_enabled: bool = False
    physical_units_enabled: bool = False

    # Publication gate (audit A02-A04): generated text is held until checked (no draft deltas), and prose that
    # `query.prose_support` cannot establish is replaced by the cited passages. Turning it off publishes unproved prose.
    publication_gate: bool = True
    # Who does the deterministic arithmetic of table operations (`intelligence/tables/executor.py`): "python" (the reference),
    # "shadow" (both, Python's result used, differences recorded) or "rust" (`docketd execute` only; a refusal or an
    # unavailable core refuses, never a Python fallback). The daemon gives the worker the binary's path.
    rust_execution: Literal["python", "shadow", "rust"] = "python"
    rust_execution_bin: str | None = None

    # DEFAULT ON (env DOCKET_UNIFIED_ENGINE_ENABLED=false turns it off). E5 unified answering engine: per question,
    # deterministic heuristics (no model call) pick one existing route (ordinary retrieval, identity-first, structured
    # clause evidence, deterministic table operations, or multi-document comparison), required evidence is checked
    # with at most one targeted retrieval retry, and the decision is recorded in `QueryResult.unified`. It does not
    # widen scope. Off = unchanged.
    unified_engine_enabled: bool = True

    # DEFAULT ON (env DOCKET_EXPLICIT_SOURCE_RESOLUTION=false turns it off). A question that explicitly names its
    # source is held to it: (1) a document named by the words of its file name ("the NCCoE consortium CRADA template")
    # resolves through E1 when the capitalised-name resolver finds nothing (unique full match only; a tie is
    # ambiguous, never picked); (2) a table named by its printed identifier ("Table I-A") is resolved within the
    # allowed scope to the evidence unit whose caption or heading carries it, and that unit's caption, table-row and
    # footnote chunks are searched even when the caption is not in the global top-k. Identical identifiers in different
    # documents are ambiguous and add nothing. An unresolved name is never treated as proof that nothing exists.
    explicit_source_resolution: bool = True

    # DEFAULT ON (env DOCKET_SPREADSHEET_RECOVERY_ENABLED=false turns it off; table routing only has an effect
    # together with `unified_engine_enabled` and `table_query_enabled`). Spreadsheet recovery: (1) a question that names
    # tabular data by kind or by file-name words ("the population CSV", "the earthquake catalogue") goes to the table
    # path, with the tables of the files whose name words it uses offered even when retrieval found none of their
    # rows; (2) min/max answers also name the row by its description column (a place, a name) when the table has
    # exactly one; (3) a superlative that names a measure ("deepest", "longest") counts as a highest/lowest request in
    # the plan check. Nothing else changes: every table refusal stays. Off = unchanged.
    spreadsheet_recovery_enabled: bool = True
    # H1 (doc 46); experimental, all off: section rows without a merge, read from layout evidence (bold, indent, a subtotal row)
    spreadsheet_section_evidence: bool = False
    # unit statements with their source text and location on every operand, lookups included; conflicts stay explicit
    table_unit_provenance: bool = False
    # the planner is shown a repeated row label with the number of times and the source rows it occurs on
    planner_repeated_labels: bool = False
    # a one-word, unique block-heading overlap may ground a "Block / Label" filter value (default: three words)
    heading_single_word_grounding: bool = False
    # H2-A: the planner's JSON schema is compiled from the execution models (one branch per operation). Off by default.
    planner_typed_schema: bool = False
    # H2-A: two source-supported grounding rules in the plan check (shared type words; an average measure the question names).
    planner_source_grounding: bool = False
    # H2-A: read a snake_case unit suffix ("_pct", "_g") when the same table states its other units that way.
    table_unit_suffixes: bool = False
    # DQC-2: when the one plan the planner proposed is refused only because a filter value the question does not name was
    # taken from the table, or because the same plan is valid on several authorized documents, report each supported reading
    # (or each document's own figure) separately instead of refusing; also completes shortened filter values, accepts a
    # unique source completion of a named value, and refuses to call a heading row's blank figure "empty".
    table_alternatives: bool = False
    # DQC-2: read headings the file's own cells state when a title line (CSV), a metadata line, suffixed years ("2026F") or a
    # column-number row (workbooks) sits above them. Applies at ingestion: files already ingested need re-ingestion.
    heading_recovery: bool = False
    # Text crossed out on a PDF page (a hairline through its middle, or a StrikeOut annotation) keeps its characters and
    # gains "[crossed out on the page]" after it, so a struck figure is not read as current. Applies at ingestion.
    pdf_format_marks: bool = False
    # DQC-2: when the passages come from more than one document, the answer prompt asks that differing values be reported
    # per document instead of choosing one (the text path's counterpart of `table_alternatives`).
    answer_source_conflict_note: bool = False
    # SEC-1: retrieved passages are wrapped in typed, fenced channels (`<<DOCKET-DATA channel=document>>`) and the system prompt says
    # that only the user and the application instruct. Changes the prompt's shape, so it stays off until a real-model check.
    typed_context_channels: bool = False
    # SEC-4: a figure the answer states that is in the evidence but belongs to another entity, period or quantity than asked
    # makes the answer partial ("Not established", both values shown). Deterministic, no model.
    answer_binding_enabled: bool = True
    # Recovery of the integrated table path (default off). Deterministic repairs of correct plans the checks refused for
    # a wrong reason (a day of the month printed in the table's own caption, a year heading with a status letter such as
    # "2026F", a code such as "GS-13" for a stored "13"), a line bound to its section by the source's own indentation, a
    # difference expressed as a percentage of one named operand, and wider candidate tables (every table of the files the
    # question names by distinctive words, at least one per retrieved document).
    table_recovery: bool = False
    # Recovery: the planner may propose several single-table parts (two or three figures from different tables or
    # documents) combined by code with unit checks. Every part is validated and executed as an ordinary plan.
    table_combine: bool = False
    # The planner's table view names each column's role (row names / figures) so row names are not used as columns.
    table_source_bound: bool = False

    # EXPERIMENTAL, DEFAULT OFF (env DOCKET_COVERAGE_GUARD_ENABLED=true; only has an effect together with
    # `unified_engine_enabled`). E6.2 required-evidence coverage guard: when a question asks for known facts (term,
    # governing law, ...) of identifiable documents, each (document x fact) is checked against the retrieved passages
    # deterministically (no model call); gaps get ONE scoped retrieval retry, and what stays unsupported is stated as a
    # limitation to the model and in a code-built note. Questions it cannot decompose are left exactly as without it.
    coverage_guard_enabled: bool = False

    # 4, not 3: the minimum a well-behaved investigation needs is 3 agent
    # turns (search_knowledge -> read_evidence -> cited final answer). 3
    # left no headroom at all for `docket.intelligence.agent.graph.build_agent`'s
    # `force_tool_use` retry (added so the model can't skip straight to an
    # uncited answer -- see that module's docstring for the real-eval bug
    # this closes), which costs one extra turn whenever the model tries to
    # answer before actually calling read_evidence. Confirmed against a real
    # regression: `test_agent_mode_end_to_end_answers_with_real_tool_trace_
    # citations` started failing at 3 (truncated mid-tool-call, empty
    # answer) once that retry was added, and passes again at 4. Only
    # matters when a retry actually happens -- the common case (tools called
    # correctly from turn 1) is unaffected either way.
    #
    # Raised to 8 / 14 for the deterministic spreadsheet tools (doc 05 section
    # 8): the chain search_knowledge -> read_evidence -> read_range (several
    # ranges for a multi-workbook question) -> calculate (possibly several) ->
    # cited answer needs 6+ model turns and ~8 tool calls on its own, and a
    # `force_tool_use` retry (one extra turn) or one rejected tool call must
    # still fit. Each iteration is an `agent` + `gateway` node pair, so 8
    # iterations stay well inside the recursion_limit of 50 set in
    # `QueryService._ask_agent`.
    max_agent_iterations: int = 8
    max_agent_tool_calls: int = 14

    # Upgrade doc 03 section 6: how long a TOMBSTONED source's retention
    # countdown runs before it's eligible to advance to HARD_DELETE_PENDING
    # (`SourceManager.sweep_expired_retentions`). A single global default,
    # not per-source/per-connector-type -- decided as simple to start with;
    # can be split later once a real connector exists to justify the extra
    # config surface.
    tombstone_retention_days: int = 30

    # Upgrade doc 03 section 8: how long a zero-referenced blob sits in
    # `trash/` before `ContentAddressedStore.sweep_trash` permanently
    # deletes it. Deliberately independent of, and shorter than,
    # `tombstone_retention_days` -- this window is a last-resort safety
    # margin against a buggy purge job, not a chance for a deleted source to
    # reappear. Conflating the two would leave a blob double-counted against
    # the storage budget (part 01 section 7) for up to 30 days for no real
    # benefit.
    blob_trash_grace_days: int = 7

    @property
    def page_images_needed(self) -> bool:
        return bool(
            self.store_page_images
            or self.visual_index_enabled
            or self.formula_transcription_enabled
        )

    @property
    def documents_build_enabled(self) -> bool:
        on = ("on", "1", "true", "yes")
        return self.documents_build or any(
            str(v).lower() in on for v in (self.doc_routing, self.field_lookup, self.family_latest, self.kag_scoping, self.doc_identity_routing)
        )

    @property
    def sqlite_path(self) -> Path:
        return self.data_dir / "docket.sqlite3"

    @property
    def lancedb_path(self) -> Path:
        return self.data_dir / "lancedb"

    @property
    def index_manifest_path(self) -> Path:
        # Next to (not inside) the LanceDB directory, so LanceDB never sees it.
        return self.data_dir / "index_manifest.json"

    @property
    def evidence_store_path(self) -> Path:
        return self.data_dir / "evidence_store"

    def ensure_data_dirs(self) -> None:
        self.data_dir.mkdir(mode=0o700, parents=True, exist_ok=True)  # a new library is private to its owner
        _make_private(self.data_dir)  # an existing one is made private too: everything below it is then out of reach
        self.lancedb_path.mkdir(mode=0o700, parents=True, exist_ok=True)
        for sub in ("objects", "manifests", "quarantine", "trash"):
            (self.evidence_store_path / sub).mkdir(mode=0o700, parents=True, exist_ok=True)


settings = Settings()
