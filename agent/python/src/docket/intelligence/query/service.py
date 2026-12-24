"""`QueryService` -- routes a question to the fast path or the bounded
investigation agent, then answers it with citation validation either way.

This used to be single-path only (see git history / the previous version of
this docstring): always direct retrieve->generate, the spike's validated
"fast path" (`archive/spike/query.py`, see `archive/spike/RESULTS.md` "Retrieval Quality" --
12/12 correct on the eval set). That routing decision depended on the Agent
Runtime Manager / Policy Gateway pattern (CP9), which is now done
(`docket.intelligence.agent.graph.build_investigation_agent`) -- so `ask()` now classifies
each question (`docket.intelligence.query.classifier.QueryClassifier`) and routes it to
either:

- FAST: the original hybrid retrieval -> evidence resolution ->
  citation-grounded generation -> citation validation flow, unchanged.
- AGENT: the bounded LangGraph investigation agent, given the question
  directly and left to call `search_knowledge`/`read_evidence` itself; its
  citations are reconstructed from the actual tool-call trace afterwards
  (see `_citations_from_agent_messages`) and validated through the exact
  same `validate_citations` logic as the fast path, so citation-quality
  behavior is consistent between both paths.
"""

from __future__ import annotations

import json
from docket.core.sampling import sampling
from contextvars import ContextVar
import logging
import re
from contextlib import nullcontext
from dataclasses import replace as dataclass_replace
from typing import Any, Callable

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from pydantic import BaseModel, field_validator
from sqlalchemy import Engine, text

from docket.intelligence.query.authorization import authorize_query
from docket.intelligence.query.timing import phase, record_question, timed_phase
from docket.intelligence.agent.graph import build_investigation_agent
from docket.intelligence.agent.run_context import (
    RunContext,
    bind_run_context,
    current_boundary_ids,
    current_extra_queries,
    current_search_scope,
)
from docket.core.config import Settings
from docket.core.config import settings as default_settings
from docket.inference.providers.gateway import (
    GenerationRefusedError,
    InferenceError,
    InferenceGateway,
    StreamingInferenceGateway,
    strip_think_block,
)
from docket.intelligence.query.classifier import HeuristicQueryClassifier, QueryClassifier, QueryMode
from docket.intelligence.query.trust import AbstentionReason
from docket.intelligence.tables import contract as table_contract
from docket.intelligence.query.completeness import check_completeness, repair_instruction
from docket.intelligence.query.conversation import ConversationTurn, format_history_block, trim_history
from docket.documents.parsing.pdf_marks import MARK_NOTE
from docket.intelligence.query.citations import (
    CITATION_TAG_PATTERN,
    build_context_block,
    MULTI_DOCUMENT_NOTE,
    CROSSED_OUT_NOTE,
    SOURCE_CONFLICT_NOTE,
    absence_note,
    multi_document_note,
    source_check,
    source_note,
    compile_citations,
    repair_bare_citations,
    validate_citations,
)
from docket.intelligence.query.latex import normalize_latex
from docket.intelligence.query import datediff, diag_trace, hardening, injection
from docket.intelligence.query.citation_audit import figures as citation_audit_figures
from docket.prompts.query import (
    ADAPTIVE_QUOTE_NOTE,
    CONDITION_QUANTITY_NOTE,
    COMPUTE_PLAN_SYSTEM_PROMPT,
    compute_note,
    compute_plan_prompt,
    period_ambiguity_note,
    rewrite_prompt,
)
from docket.intelligence.query.compute import (
    ComputeFallback,
    derivation_for_record,
    execute_plan,
    looks_computational,
    parse_plan,
    plan_to_dicts,
    record_for,
)
from docket.intelligence.query.prompts import (
    ABSTENTION_PHRASE,
    AGENT_SYSTEM_PROMPT,
    AGENT_SYSTEM_PROMPT_WITH_HISTORY,
    REWRITE_SYSTEM_PROMPT,
    SYSTEM_PROMPT,
    SYSTEM_PROMPT_WITH_HISTORY,
)
from docket.intelligence.query.scope import (
    QueryScope,
    ResolvedScope,
    ScopeKind,
    empty_scope_message,
    resolve as resolve_scope,
)
from docket.intelligence.query import coverage as coverage_guard
from docket.intelligence.query import adaptive, table_rows, unified
from docket.knowledge.retrieval.authorization import evidence_scope
from docket.intelligence.analysis.observe import TABULAR_SUFFIXES, stems
from docket.documents.structure.reader import StructureReader
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.query import TableQuery
from docket.intelligence.verification.shadow import shadow_verify
from docket.intelligence.query.signals import (
    PeriodAmbiguity,
    QuerySignals,
    detect_period_ambiguity,
    extract_signals,
    has_period,
    find_named_sources,
    load_eligible_files,
    load_eligible_versions,
    load_ineligible_names,
    load_version_identity,
    may_name_a_file,
)
from docket.core.db.engine import get_session_factory
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.evidence.structure_store import load_structure, structure_path
from docket.documents.parsing.structure import SCHEMA_VERSION as STRUCTURE_SCHEMA_VERSION
from docket.knowledge.evidence.workbook_reader import WorkbookReader
from docket.documents.parsing.tokens import get_token_counter
from docket.knowledge.documents import identity_first, kag as kag_graph, reference_resolution, routing
from docket.knowledge.documents.layer import flag as flag_on
from docket.knowledge.retrieval.clauses import ask_clauses, clauses_for_documents, document_markers
from docket.knowledge.retrieval.continuity import bridge_boundaries
from docket.knowledge.retrieval.hybrid import expand_heading_bodies, expand_table_captions, hybrid_search, resolve_explicit_tables
from docket.knowledge.retrieval.id_followup import followup_chunk_ids
from docket.knowledge.retrieval.resolver import ChunkNotFoundError, EvidenceResolver, ResolvedEvidence

logger = logging.getLogger(__name__)

#: Passages of each ask of a multi-part question (searched alone inside its document) that are guaranteed evidence.
ASK_RESERVE = 2

# Shown when a question names a file that cannot be searched (M-B2; flag-independent). Names nothing: the same
# text for a revoked, superseded, pending, unknown or out-of-scope file, so it cannot reveal which one it was.
# The authorization boundary of the question being answered on this thread/task (set by `ask`); read by `_query_signals`.
_NAME_BOUNDARY: ContextVar = ContextVar("docket_name_boundary", default=None)

SOURCE_UNAVAILABLE_MESSAGE = (
    "A file you named is not available to search (it was removed, replaced by a newer "
    "version, or is not ready), so no other file was searched."
)

# Identity-first retrieval (flag value "first"): constant text that names nothing, so it cannot reveal whether a
# document exists outside what the caller may search.
UNKNOWN_DOCUMENT_MESSAGE = (
    "Your question names a document or party that none of the documents available to this question mentions, "
    "so no other document was searched."
)
AMBIGUOUS_DOCUMENT_MESSAGE = (
    "More than one document fits the name in your question. Select the document you mean and ask again."
)

# M-B4: refusals for a multi-file question whose answer context cannot hold every file the question names. Neither
# message names a file (the files are authorized and typed by the user, but the text stays constant and reason-free).
NO_COVERAGE_MESSAGE = (
    "No comparison was made: at least one of the files you named has no searchable content for this question, "
    "so an answer would not cover all of them."
)
TOO_MANY_SOURCES_MESSAGE = (
    "Too many files were named to compare in one answer. Name fewer files, or ask about them one at a time."
)
CONTEXT_TOO_SMALL_MESSAGE = (
    "The context window is too small to include evidence from every file you named, so no comparison was made. "
    "Name fewer files, or ask about them one at a time."
)

# A rewrite longer than this is treated as a failure (a sane query is short).
_MAX_REWRITE_CHARS = 300
# A citation tag plus the blanks before it, so stripping leaves no stray gap.
_TAG_WITH_LEAD_RE = re.compile(r"[ \t]*" + CITATION_TAG_PATTERN)


class Citation(BaseModel):
    citation_label: str
    chunk_id: str
    source_display_name: str


_MAX_GRANT_FIELD = 200


# The answers code itself wrote for the current question (quoted table row, unreadable-row limitation, stored field): the
# publication gate is for generated text. Compared by exact text, so a model cannot claim the exemption by imitating one.
_CODE_BUILT: ContextVar[set[str] | None] = ContextVar("docket_code_built_answers", default=None)


def _code_built(text: str) -> str:
    built = _CODE_BUILT.get()
    if built is not None:
        built.add(normalize_latex(text))
    return text


def _is_code_built(answer: str) -> bool:
    return any(answer.startswith(text) for text in _CODE_BUILT.get() or ())


class CitationGrant(BaseModel):
    """Authorization metadata for one final citation (additive; see
    `_citation_grants`). `resolved_chunk_id` is set only when the resolver
    mapped the cited id to a different (replacement) chunk."""

    chunk_id: str
    source_id: str
    evidence_version_id: str
    resolved_chunk_id: str | None = None
    document_id: str = ""


def _grant_field_ok(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= _MAX_GRANT_FIELD and "\x00" not in value


def unique_citations(citations: list) -> list:
    """One citation per passage. The chunk id is content-addressed, so it is the passage's stable identity whichever path
    offered it (retrieval, a table result, an added identity passage)."""
    return list({c.chunk_id: c for c in citations}.values())


class QueryResult(BaseModel):
    question: str
    answer: str
    citations: list[Citation]
    abstained: bool
    validation_warnings: list[str]
    mode: str
    # Retrieved chunks left out of the prompt to fit the token budget (lowest
    # ranked first dropped); never citable.
    dropped_chunk_ids: list[str] = []
    # Follow-up rewrite used as a second retrieval query (None if no rewrite
    # ran or it was unusable). Never evidence, never cited.
    standalone_query: str | None = None
    # File names the retrieval was restricted to because the question explicitly
    # named them (None = not scoped). See `docket.intelligence.query.signals`.
    scoped_to: list[str] | None = None
    # Set (reason "period") when the answer was asked to cover each fiscal year
    # and end with a clarifying question; None otherwise.
    ambiguity: dict[str, Any] | None = None
    # Deterministic compute stage record (None unless the stage was attempted):
    # {"status": "used"|"fallback", "plan"/"plan_raw", "derivation",
    # "fallback_reason"}. See `docket.intelligence.query.compute`.
    compute: dict[str, Any] | None = None
    # Deterministic table operation record (None unless the flagged path was
    # tried): {"status": "answered"|"limitation"|"fallback", "plan",
    # "operands", "result", "verification", "refusal", ...}. A result is only
    # claimed as calculated when the status is "answered".
    table_query: dict[str, Any] | None = None
    # Shadow-mode claim verification record (None unless
    # `settings.claim_verification_shadow` is on and it produced a result):
    # {"rollup", "claims": [...], ...}. Advisory only; see `docket.intelligence.verification`.
    claim_verification: dict[str, Any] | None = None
    # Unified-engine record (None unless `settings.unified_engine_enabled` and the question was planned):
    # {"route", "reason", "executed", "coverage": {...}, ...}. Diagnostics only; see `query.unified`.
    unified: dict[str, Any] | None = None
    # Query scope the question ran inside (None = no scope was given): its human
    # label and how many eligible documents it held when resolved.
    scope_label: str | None = None
    scope_file_count: int | None = None
    # How much of the searched documents was indexed when the question was
    # asked mid-index: {"indexed": n, "total": m, "indexing": True}. Never set
    # by retrieval; the interface that knows a job was running fills it in.
    index_coverage: dict[str, Any] | None = None
    # AbstentionReason value when the abstention has a specific code (an empty
    # or out-of-scope boundary); None otherwise.
    abstention_reason: str | None = None
    # INT-05 deterministic citation audit (None when it did not run): {"violations": [{"code", "detail"}], "unauthorized",
    # "rejected": [chunk ids], "checked": {...}}. See `query.citation_audit`.
    answer_checks: dict[str, Any] | None = None
    # Per-citation evidence-read authorization metadata derived from the
    # authoritative resolver against this question's own scope. Empty when
    # abstained, uncited, or nothing could be proven.
    evidence_grants: list[CitationGrant] = []
    # Optional for older consumers. Seconds, exclusive phases plus overhead.
    latency_by_phase: dict[str, float] | None = None
    latency_s: float | None = None
    # Document layer record (None unless a DOCKET_DOC_ROUTING/FIELD_LOOKUP/
    # FAMILY_LATEST flag did something): {"routed": [...], "lookup": field, ...}.
    doc_layer: dict[str, Any] | None = None
    # Answer-level completeness of an explicit multi-document comparison (None = not applicable): {"status":
    # "verified"|"incomplete"|"unverified", "documents": [{"name", "status"}]}. See `query.completeness`.
    completeness: dict[str, Any] | None = None
    # Opt-in development diagnostic trace (None unless explicitly requested; see `query.diag_trace`).
    diagnostic_trace: dict[str, Any] | None = None

    @field_validator("citations")
    @classmethod
    def _one_citation_per_passage(cls, citations: list) -> list:
        return unique_citations(citations)


# Tools whose successful results make chunks citable on the agent path.
_CITABLE_TOOLS = ("read_evidence", "read_range", "calculate")


def _citations_from_agent_messages(
    messages: list, resolver: EvidenceResolver
) -> list[ResolvedEvidence]:
    """Reconstructs the citation universe an agent run actually earned, from
    its message trace, instead of from an upfront retrieval set (there isn't
    one on the agent path -- the agent decides what to look at).

    Walks `messages` for `ToolMessage`s produced by a *successful*
    `read_evidence`, `read_range` or `calculate` call (the latter two carry
    the row chunks they read in `chunk_ids`; see `_CITABLE_TOOLS`) --
    below, "`read_evidence`" is the original, fully-described case: one whose corresponding `AIMessage` tool_call was
    named "read_evidence" (correlated via `tool_call_id`, not
    `ToolMessage.name` -- `docket.intelligence.agent.policy_gateway.make_policy_gateway`
    never sets `name` on the `ToolMessage`s it builds, only `tool_call_id`,
    so that id is the only reliable link back to which tool was called) and
    whose JSON content does NOT contain an "error" key (an invented/mistyped
    chunk_id -- see `docket.intelligence.agent.tools.make_read_evidence_tool`). Each
    surviving call's `chunk_id` (present in that JSON since the fix in this
    same change) is collected in first-seen order, deduped, then resolved in
    one batch via `resolver.resolve_many`.

    If the agent made zero successful `read_evidence` calls (answered from
    `search_knowledge` snippets alone, got fully policy-blocked, or hit the
    iteration cap before reading anything), `chunk_ids` is empty and
    `resolve_many` returns `[]` -- not an error. The caller then validates
    the answer against an empty citation universe, same as any other case
    with no real evidence backing it: any claim would be flagged uncited,
    any bracketed tag the model still emitted would be flagged unknown. That
    mirrors reality (nothing was actually looked at) rather than inventing a
    separate agent-only rule for "no citations available".

    Pure aside from the `resolve_many` call -- no LangGraph/LLM involved --
    so it's directly unit-testable with a hand-built message list.
    """
    call_name_by_id: dict[str, str] = {}
    for message in messages:
        if isinstance(message, AIMessage):
            for call in getattr(message, "tool_calls", None) or []:
                call_name_by_id[call["id"]] = call["name"]

    seen: set[str] = set()
    chunk_ids: list[str] = []
    for message in messages:
        if not isinstance(message, ToolMessage):
            continue
        tool_name = call_name_by_id.get(message.tool_call_id)
        if tool_name not in _CITABLE_TOOLS:
            continue
        try:
            payload = json.loads(message.content)
        except (TypeError, ValueError):
            continue
        if not isinstance(payload, dict) or "error" in payload:
            continue
        # read_evidence returns one `chunk_id`; read_range/calculate return the
        # row chunks (`chunk_ids`) that hold the cells they read.
        found = [payload.get("chunk_id")] if tool_name == "read_evidence" else payload.get("chunk_ids")
        for chunk_id in found if isinstance(found, list) else []:
            if not chunk_id or not isinstance(chunk_id, str) or chunk_id in seen:
                continue
            seen.add(chunk_id)
            chunk_ids.append(chunk_id)

    try:
        return resolver.resolve_many(chunk_ids)
    except ChunkNotFoundError:
        # Evidence can be revoked between the tool call and finalization.
        return []


def _used_calculation(messages: list) -> bool:
    return any(
        call.get("name") in ("calculate", "read_range")
        for message in messages if isinstance(message, AIMessage)
        for call in (getattr(message, "tool_calls", None) or [])
    )


class QueryService:
    """Ties classification, hybrid retrieval, the investigation agent,
    generation, and citation validation together behind one
    `ask(question) -> QueryResult` call."""

    _multi_question = False  # the current question asks for several documents (see `_note_multi`)
    _partial_name: str | None = None  # the one identified document when the others were not

    def __init__(
        self,
        *,
        engine: Engine,
        table: Any,
        gateway: InferenceGateway,
        resolver: EvidenceResolver,
        top_k: int = default_settings.default_top_k,
        classifier: QueryClassifier | None = None,
        settings: Settings = default_settings,
        agent: Any | None = None,
        trace_callback: Callable[[dict[str, Any]], None] | None = None,
        page_table: Any | None = None,
        manifest_guard: Any | None = None,
        workbook_reader: WorkbookReader | None = None,
    ):
        """
        `classifier` defaults to `HeuristicQueryClassifier()` -- zero-cost,
        deterministic routing with no dependencies of its own.

        `page_table` (visual retrieval checkpoint 3) is an optional LanceDB
        `pages` table (see `docket.knowledge.index.visual_index`), threaded straight
        through to `hybrid_search`'s own `page_table` parameter on the FAST
        path. Defaults to `None`, in which case `_ask_fast` calls
        `hybrid_search` exactly as it did before this parameter existed --
        callers that don't know about visual retrieval (every existing
        caller) get byte-for-byte unchanged behavior. Callers wire it in only
        when `settings.visual_index_enabled` is `True` (see `cli/main.py`'s
        `query` command and `cli/interactive/session.py`'s
        `_default_factory` for the two real wiring sites); the AGENT path's
        `search_knowledge` tool (`docket.intelligence.agent.tools`) is unaffected and
        still runs 2-way fusion only -- out of scope for this checkpoint.

        The investigation agent is deliberately NOT built here. Building one
        means constructing real `search_knowledge`/`read_evidence` LangChain
        tools and a compiled LangGraph graph (`build_investigation_agent`)
        -- work that should not be paid on every `QueryService` construction
        or every FAST-mode query, since FAST is still the common case (see
        `HeuristicQueryClassifier`'s docstring). Instead, `QueryService`
        keeps exactly what `build_investigation_agent` needs to build one
        itself (`engine`/`table`/`gateway`/`resolver`, already required
        here for the fast path anyway, plus `settings` for the
        iteration/tool-call budget) and builds it lazily, once, on first
        AGENT-mode use (see `_get_agent`).

        `agent` is an escape hatch accepting an already-compiled agent graph
        (anything with an `.invoke(state, config=...)` method returning a
        state dict shaped like `docket.intelligence.agent.policy_gateway.AgentState`)
        directly, instead of having `QueryService` build one. Two reasons
        this exists as its own parameter rather than folding into the lazy
        path: (1) tests -- unit-testing the AGENT branch's citation
        reconstruction needs a fake/stub agent that returns a canned
        message trace without ever touching LangGraph or Ollama; injecting
        one here is the cleanest way to do that (2) callers that already
        have a pre-built agent (e.g. one shared across several
        `QueryService` instances, or configured differently than
        `build_investigation_agent`'s defaults) can hand it over directly.
        When given, it's used as-is and `settings` is ignored for
        agent-building purposes.
        """
        self._engine = engine
        self._table = table
        self._gateway = gateway
        self._resolver = resolver
        self._top_k = top_k
        self._classifier = classifier or HeuristicQueryClassifier()
        self._settings = settings
        self._agent = agent
        self._trace_callback = trace_callback
        self._page_table = page_table
        # Refuses queries when the index manifest names a different embedding
        # model (see `docket.knowledge.index.manifest`); `None` skips the check.
        self._manifest_guard = manifest_guard
        # Only used by the flagged compute stage; built lazily when not injected.
        self._workbook_reader = workbook_reader
        # No per-run state lives on this shared instance: each ask() creates a
        # `RunContext` (see `docket.intelligence.agent.run_context`).

    @timed_phase("scope_resolve")
    def _query_signals(
        self, question: str, standalone: str | None, history: list[ConversationTurn] | None
    ) -> QuerySignals | None:
        """Deterministic signals for this turn (None when both signal features
        are off). The scope comes from the literal question, else from the
        follow-up rewrite (which carries a file named earlier in the
        conversation); `has_period` is true when the question, the rewrite or
        the conversation so far states a period, so a follow-up never re-asks."""
        if not (self._settings.query_scope_enabled or self._settings.query_ambiguity_enabled):
            return None
        files = load_eligible_files(self._engine)
        boundary = _NAME_BOUNDARY.get()
        if boundary is not None and getattr(boundary, "kind", None) == ScopeKind.DOCUMENTS and boundary.version_ids is not None:
            # An explicit document selection is an authorization: a file outside it is, for name resolution, a file that does not
            # exist, so a question that names one is answered exactly as a question naming a file that was never there.
            allowed_versions = set(boundary.version_ids)
            files = [f for f in files if f.version_id in allowed_versions]
        # E1b (verbatim full file name, punctuation-safe) only with the M-B1 flag on: flag off is unchanged.
        verbatim = flag_on(getattr(self._settings, "doc_identity_routing", "off")) or self._identity_first_on()
        exact_short = bool(getattr(self._settings, "semantic_recovery_enabled", False))
        signals = extract_signals(question, files, verbatim_names=verbatim, exact_short_names=exact_short)
        if not signals.scoped and standalone:
            alt = extract_signals(standalone, files, verbatim_names=verbatim, exact_short_names=exact_short)
            if alt.scoped:
                signals = dataclass_replace(
                    signals, scope_version_ids=alt.scope_version_ids, scope_files=alt.scope_files
                )
        if self._settings.query_scope_enabled:
            signals = self._classify_named_sources(signals, files, question, standalone)
        period = signals.has_period or any(
            has_period(text)
            for text in [standalone or "", *[f"{t.question} {t.answer}" for t in history or []]]
        )
        return dataclass_replace(signals, has_period=period)

    def _classify_named_sources(
        self, signals: QuerySignals, files: list, question: str, standalone: str | None
    ) -> QuerySignals:
        """M-B2/M-B3: classify every explicitly named file (question and rewrite) as available / unavailable /
        unknown, then complete the source set.

        - `named_gap`: an explicitly named file cannot be part of the answer (unavailable, or a quoted file name the
          library never held): the caller abstains with SOURCE_UNAVAILABLE.
        - Two or more AVAILABLE named files (taken from the question itself, else from the follow-up rewrite) become
          ONE scope, their union, and `named_scope` lists each file's versions so the fast path can make sure every
          one of them is represented in the evidence. A mention only narrows: nothing here adds a version outside the
          eligible set, and the caller still intersects with the selected boundary.
        - `named_variants`: a name carried by distinct sources with different content is not one document; the caller
          refuses unless the boundary leaves a single variant. Byte-identical copies are one variant.
        Questions that cannot name a file at all (no quote, file noun or extension) skip the extra query entirely."""
        texts = [t for t in dict.fromkeys(x for x in (question, standalone) if x) if may_name_a_file(t)]
        if not texts:
            return signals
        ineligible = load_ineligible_names(self._engine)
        names = [f.name for f in files]
        by_name: dict[str, set[str]] = {}
        display: dict[str, str] = {}
        for f in files:
            by_name.setdefault(f.name.lower(), set()).add(f.version_id)
            display.setdefault(f.name.lower(), f.name)
        gap = False
        groups: dict[str, set[str]] = {}
        scope_keys: list[str] = []
        for text_ in texts:
            ns = find_named_sources(text_, names, ineligible,
                                    exact_short_names=bool(getattr(self._settings, "semantic_recovery_enabled", False)))
            gap = gap or bool(ns.unavailable) or bool(ns.unknown)
            for n in ns.available:
                groups.setdefault(n, set()).update(by_name.get(n, ()))
            if not scope_keys and ns.available:
                scope_keys = list(ns.available)          # the question's own names win over the rewrite's
        variants: list[tuple[tuple[str, ...], ...]] = []
        multi = [n for n in groups if len(groups[n]) > 1]
        if multi:
            ident = load_version_identity(self._engine, [v for n in multi for v in groups[n]])
            for n in sorted(multi):
                by_hash: dict[str, list[str]] = {}
                sources: set[str] = set()
                for v in sorted(groups[n]):
                    sid, ch = ident.get(v, (v, v))
                    sources.add(sid)
                    by_hash.setdefault(ch, []).append(v)
                if len(sources) > 1 and len(by_hash) > 1:
                    variants.append(tuple(tuple(vs) for _, vs in sorted(by_hash.items())))
        scope_groups = tuple(tuple(sorted(by_name.get(k, ()))) for k in sorted(scope_keys))
        scope_ids, scope_files = signals.scope_version_ids, signals.scope_files
        if len(scope_groups) >= 2 and not gap:
            scope_ids = sorted({v for g in scope_groups for v in g})
            scope_files = [display[k] for k in sorted(scope_keys)]
        return dataclass_replace(
            signals,
            scope_version_ids=scope_ids,
            scope_files=scope_files,
            named_gap=gap,
            named_groups=tuple(tuple(sorted(g)) for _, g in sorted(groups.items())),
            named_scope=scope_groups if len(scope_groups) >= 2 and not gap else (),
            named_variants=tuple(variants),
        )

    def _ensure_named_coverage(
        self, question: str, standalone: str | None, ranked: list, signals: QuerySignals | None,
        boundary: ResolvedScope | None,
    ) -> list:
        """M-B3: when the question names two or more available files, every one of them must be represented in the
        evidence, not just the one that happens to rank best. The global scoped search already ran inside the union
        of the named files; a file with fewer than `per_doc` chunks in it gets its own scoped search (inside that
        file's versions only, intersected with the selected boundary) and the missing top chunks replace the
        lowest-ranked chunks of over-represented files. Nothing outside the union can enter; nothing already
        guaranteed is evicted. Costs one extra hybrid search per under-represented file."""
        groups = [tuple(g) for g in getattr(signals, "named_scope", ())] if signals is not None else []
        if len(groups) < 2:
            groups = self._document_groups(signals, boundary)
        if len(groups) < 2:
            return ranked
        allowed = set(boundary.version_ids) if boundary is not None and boundary.version_ids is not None else None
        if allowed is not None:
            groups = [tuple(v for v in g if v in allowed) for g in groups]
        groups = [g for g in groups if g]
        if len(groups) < 2:
            return ranked
        limit = max(self._top_k, 1)
        per_doc = max(1, min(2, limit // len(groups)))
        with self._engine.connect() as conn:
            ids = [rc.chunk_id for rc in ranked]
            vid_of: dict[str, str] = {}
            for i in range(0, len(ids), 400):
                part = ids[i:i + 400]
                rows = conn.execute(
                    text("SELECT id, evidence_version_id FROM chunks WHERE id IN ("
                         + ",".join(f":c{j}" for j in range(len(part))) + ")"),
                    {f"c{j}": c for j, c in enumerate(part)},
                ).all()
                vid_of.update({c: v for c, v in rows})
        group_of = {v: gi for gi, g in enumerate(groups) for v in g}
        have: list[list] = [[] for _ in groups]
        for rc in ranked:
            gi = group_of.get(vid_of.get(rc.chunk_id, ""))
            if gi is not None:
                have[gi].append(rc)
        present = {rc.chunk_id for rc in ranked}
        injected: list = []
        for gi, g in enumerate(groups):
            if len(have[gi]) >= per_doc:
                continue
            for rc in self._hybrid(question, standalone, list(g), top_k=per_doc * 2):
                if len(have[gi]) >= per_doc:
                    break
                if rc.chunk_id not in present:
                    present.add(rc.chunk_id)
                    have[gi].append(rc)
                    injected.append(rc)
        if not injected:
            return ranked
        protected = {rc.chunk_id for lst in have for rc in lst[:per_doc]}
        keep = list(ranked)
        over = len(keep) + len(injected) - limit
        i = len(keep) - 1
        while over > 0 and i >= 0:
            if keep[i].chunk_id not in protected:
                del keep[i]
                over -= 1
            i -= 1
        return keep + injected

    def _get_agent(self) -> Any:
        if self._agent is None:
            self._agent = build_investigation_agent(
                engine=self._engine,
                table=self._table,
                gateway=self._gateway,
                resolver=self._resolver,
                settings=self._settings,
                trace_callback=self._trace_callback,
                top_k=self._top_k,
                manifest_guard=self._manifest_guard,
                page_table=self._page_table,
                extra_queries_provider=current_extra_queries,
                scope_provider=current_search_scope,
                boundary_provider=current_boundary_ids,
            )
        return self._agent

    @record_question
    @authorize_query
    def ask(
        self,
        question: str,
        mode: QueryMode | None = None,
        history: list[ConversationTurn] | None = None,
        scope: QueryScope | None = None,
        *,
        on_progress: Callable[[str], None] | None = None,
        on_delta: Callable[[str], None] | None = None,
        diagnostics: bool | None = None,
        diagnostics_excerpts: bool | None = None,
    ) -> QueryResult:
        """Answer `question` (see `_ask_impl`). The question's authorization boundary is held in a per-call context variable so
        that file-name resolution (`_query_signals`) never sees a document outside an explicit selection."""
        token = _NAME_BOUNDARY.set(None)
        built = _CODE_BUILT.set(set())
        try:
            gated = self._gated()
            result = self._ask_impl(question, mode, history, scope, on_progress=on_progress,
                                    on_delta=None if gated else on_delta,
                                    diagnostics=diagnostics, diagnostics_excerpts=diagnostics_excerpts)
            if gated and on_delta is not None:
                try:
                    on_delta(result.answer)
                except Exception:  # noqa: BLE001 -- a client's callback never changes the answer
                    logger.warning("delta callback failed", exc_info=True)
            return result
        finally:
            _CODE_BUILT.reset(built)
            _NAME_BOUNDARY.reset(token)

    def _ask_impl(
        self,
        question: str,
        mode: QueryMode | None = None,
        history: list[ConversationTurn] | None = None,
        scope: QueryScope | None = None,
        *,
        on_progress: Callable[[str], None] | None = None,
        on_delta: Callable[[str], None] | None = None,
        diagnostics: bool | None = None,
        diagnostics_excerpts: bool | None = None,
    ) -> QueryResult:
        """Answer `question`, routing to FAST or AGENT.

        `mode`, when given, skips `self._classifier.classify(question)`
        entirely and routes directly -- for callers (e.g. the desktop
        sidecar's `query.ask` op) that want to let the caller force a mode
        explicitly rather than rely on `HeuristicQueryClassifier`'s
        phrasing-based guess. When omitted (the default), behavior is
        unchanged from before this parameter existed: the question is
        classified and routed based on that result.

        `history` holds prior conversation turns (oldest first), used only to
        resolve references in `question`. Retrieval still uses the literal
        latest question, and citations are validated against this turn's
        evidence only. None/empty behaves exactly as without history.

        `scope` (default None = search everything, exactly as before) is an
        outer boundary resolved once per question: searches and evidence reads
        stay inside it, a file named in the question can only narrow it, and a
        scope that holds nothing returns an explicit "nothing indexed" result
        without searching or calling the model.

        `on_progress` optionally receives phase names before work starts. Its
        failures are ignored. Timings include exclusive phases and overhead
        in seconds, with skipped phases at zero.

        `on_delta` optionally receives the answer text as the model generates
        it (FAST path, when the gateway can stream; otherwise it is simply
        never called). The streamed text is UNVALIDATED: citations are checked
        only after generation ends, so the returned `QueryResult.answer` is the
        only text a caller may present as final -- it can differ from the
        concatenated deltas (abstention on invalid citations, repair, latex
        normalization). Its failures are ignored; a generation failure
        mid-stream raises exactly as the non-streaming call would.
        """
        diag = diag_trace.DiagTrace.create(diagnostics, diagnostics_excerpts)  # None unless explicitly requested
        mode_given = mode is not None
        with phase("scope_resolve"):
            if mode is None:
                mode = self._classifier.classify(question)
            boundary: ResolvedScope | None = (
                resolve_scope(self._engine, scope) if scope is not None else None
            )
        _NAME_BOUNDARY.set(boundary)
        if diag is not None:
            diag.set_scope(None if boundary is None else boundary.version_ids,
                           boundary.label if boundary is not None else None)
        if boundary is not None and boundary.empty:
            empty = self._abstain_for_scope(
                question, mode, boundary,
                empty_scope_message(boundary),
                boundary.reason or AbstentionReason.NO_EVIDENCE.value,
            )
            return self._diag_attach(diag, empty, None)
        trimmed = trim_history(history)
        original_question = question
        semantic_on = bool(getattr(getattr(self, "_settings", None), "semantic_recovery_enabled", False))
        analytical_reference = None
        analytical_request = False
        if semantic_on:
            from docket.intelligence.query.followup_table import analytical_followup, _EXPLANATION

            analytical_request = analytical_followup(question, trimmed)
        if semantic_on and trimmed and analytical_request:
            from docket.intelligence.query.followup_table import resolve

            resolved_question = resolve(question, trimmed)
            if resolved_question is None:
                from docket.intelligence.query.analytical_context import reconstruct_request

                analytical_reference = reconstruct_request(question, trimmed)
                if analytical_reference is not None:
                    resolved_question = analytical_reference.question
            if resolved_question is None:
                return QueryResult(question=original_question,
                    answer="Please specify the source, measure and periods for this calculation. A previous answer is not source evidence.",
                    citations=[], abstained=True, validation_warnings=[], mode=mode.value,
                    abstention_reason=AbstentionReason.INSUFFICIENT_SUPPORT.value)
            if analytical_reference is None and resolved_question != question:
                from docket.intelligence.query.followup_table import analytical_request as explicit_calculation
                from docket.intelligence.tables.contract import _holds_numbers
                from docket.intelligence.tables.question import _phrase_in, _words
                from docket.intelligence.tables.periods import heading

                if not explicit_calculation(resolved_question):
                    signals = self._query_signals(resolved_question, None, None)
                    if not self._named_source_gap(signals, boundary):
                        allowed = (boundary.version_ids if boundary is not None and boundary.version_ids is not None
                                   else [v.version_id for v in load_eligible_versions(self._engine)])
                        reader = TableEngine(get_session_factory(self._engine),
                            ContentAddressedStore(self._settings.evidence_store_path))
                        backed = any(_holds_numbers(t, c["name"]) and _phrase_in(heading(c["name"]), _words(resolved_question))
                                     for r in reader.records(allowed).values() for t in r["tables"] for c in t["columns"])
                        if not backed:
                            # A date-only narrative follow-up stays conversational.
                            resolved_question, analytical_request = question, False
            question = resolved_question
            # The request context is now explicit. Rewriting from assistant prose
            # would add another interpretation and can launder an earlier figure.
            if analytical_request:
                trimmed = []
        run = RunContext()
        kwargs: dict[str, Any] = {"boundary": boundary} if boundary is not None else {}
        scope_sink: dict[str, Any] = {"injection_events": injection.begin()}  # INT-07
        if analytical_reference is not None:
            scope_sink["analytical_reference"] = analytical_reference
        kwargs["scope_sink"] = scope_sink
        if diag is not None:
            scope_sink["diag"] = diag
            if question != original_question:
                diag.stage("question_rewritten", basis="follow-up or analytical reference resolved from history")
        table_record: dict[str, Any] | None = None
        table_result: QueryResult | None = None
        plan: unified.RoutePlan | None = None
        unified_on = bool(getattr(getattr(self, "_settings", None), "unified_engine_enabled", False))
        if unified_on and (not trimmed or semantic_on):
            plan = self._unified_plan(question, mode, mode_given, boundary)
            if semantic_on and not analytical_request and plan.route == unified.ROUTE_TABLE and (
                _EXPLANATION.search(question)
            ):
                plan = dataclass_replace(plan, route=unified.ROUTE_TEXT, reason="ordinary factual or explanatory request")
            if plan.force_fast and mode == QueryMode.AGENT and not mode_given:
                mode = QueryMode.FAST  # the per-document evidence guarantees live on the fast path
            scope_sink["unified_plan"] = plan
            if getattr(self._settings, "coverage_guard_enabled", False) and plan.route != unified.ROUTE_TABLE:
                decomp = self._coverage_decompose(question, plan)
                scope_sink["coverage_decomposition"] = decomp
                if decomp.reliable and mode == QueryMode.AGENT and not mode_given:
                    mode = QueryMode.FAST  # the per-document evidence checks live on the fast path
        if diag is not None:
            try:
                from docket.intelligence.tables import periods as _periods

                diag.bindings(
                    periods_named=sorted(_periods.asked_years(question)),
                    figures_named=sorted(format(d, "f") for d in citation_audit_figures(question))[:12],
                    entity_names=list(plan.names) if plan is not None else None,
                    titles=list(plan.titles) if plan is not None else None,
                    identifiers=list(plan.identifiers) if plan is not None else None,
                    route=(plan.route if plan is not None else None),
                    documents_resolved=[list(g) for g in plan.documents] if plan is not None else None,
                    references_resolved=[dict(r) for r in (plan.resolution if plan is not None else ())] or None,
                )
            except Exception:  # noqa: BLE001
                pass
        unified.FORCE_IDENTITY.set(plan is not None and plan.force_identity)
        adaptive.THINK_OVERRIDE.set(None)
        table_on = (
            plan.route == unified.ROUTE_TABLE if plan is not None
            else getattr(getattr(self, "_settings", None), "table_query_enabled", False)
        )
        if semantic_on and analytical_request:
            # Only explicit computation / bounded source-reconstructed follow-ups
            # can require execution independently of the existing route.
            table_on = True
        elif semantic_on and _EXPLANATION.search(question):
            table_on = False  # the same prose boundary when unified routing is disabled
        if semantic_on and (analytical_request or analytical_reference is not None):
            scope_sink["semantic_table_request"] = True
        if (table_on or analytical_reference is not None) and (not trimmed or semantic_on):
            table_result, table_record = self._ask_table(question, mode, boundary, scope_sink)
        if semantic_on and scope_sink.get("semantic_table_request") and table_result is None:
            # A failed structured request must not become an unverified text calculation.
            table_result = QueryResult(question=original_question,
                answer="The requested table evidence could not be bound completely and unambiguously. Please clarify the source, measure or period.",
                citations=[], abstained=True, validation_warnings=[], mode=mode.value,
                abstention_reason=AbstentionReason.INSUFFICIENT_SUPPORT.value, table_query=table_record)
        if table_result is not None:
            result = table_result
        else:
            if getattr(getattr(self, "_settings", None), "table_period_binding", False):
                from docket.intelligence.tables import periods

                if periods.asked_years(question):  # `_period_guard` may withdraw this answer: show nothing before it has run
                    on_delta = None
            prose = scope_sink.pop("prose_only", None)
            with evidence_scope(prose) if prose else nullcontext():
                result = (
                    self._ask_agent(question, trimmed, run, **kwargs)
                    if mode == QueryMode.AGENT
                    else self._ask_fast(question, trimmed, on_delta=on_delta, **kwargs)
                )
            if table_record is not None:
                result = result.model_copy(update={"table_query": table_record})
            if getattr(getattr(self, "_settings", None), "table_period_binding", False):
                result = self._period_guard(question, result)
        adaptive.THINK_OVERRIDE.set(None)
        # Deterministic belt-and-suspenders for the system prompt's "no
        # LaTeX" instruction (see `docket.intelligence.query.latex`'s docstring for why):
        # applied here, once, so neither path can add a new way to return an
        # answer without it. Citation tags are never a `normalize_latex`
        # target (see that module), so this can't disturb `result.citations`
        # or the validation already done inside `_ask_fast`/`_ask_agent`.
        # A table answer is built by code from file values: nothing in it is
        # LaTeX, and a pair of "$" amounts must not be read as such.
        if table_result is None and result.answer:
            # Math written by the model is rewritten to plain text BEFORE any check reads the answer: the verifier then sees the same
            # line the reader gets ("65.0/664.3 × 100 ≈ 9.8%"), and a withheld formula can never leave an empty "$$ $$" block.
            result = result.model_copy(update={"answer": normalize_latex(result.answer)})
        if table_result is None and not result.abstained and result.citations:
            result = self._reattribute_figures(result, scope_sink, original_question)
            result = self._repair_range_hedge(result, scope_sink, original_question)
        update: dict[str, Any] = (
            {} if table_result is not None else {"answer": normalize_latex(result.answer)}
        )
        update.update(self._tier_coverage(result))
        if not result.abstained and result.citations and "ids" in scope_sink:
            update["evidence_grants"] = self._citation_grants(
                result.citations, boundary, scope_sink["ids"]
            )
        update.update(self._audit_answer(result, update, boundary, scope_sink, original_question))
        if boundary is not None:
            update["scope_label"] = boundary.label
            update["scope_file_count"] = boundary.file_count
        if plan is not None:
            update["unified"] = self._unified_record(plan, mode, table_result, table_record, scope_sink)
            if scope_sink.get("thinking") is not None:
                update["unified"]["thinking"] = scope_sink["thinking"]
        if semantic_on and question != original_question:
            update["question"] = original_question
            contextual = dict(result.table_query or {})
            contextual["request_context"] = {"original": original_question, "resolved": question,
                                              "basis": "prior user request; source operands revalidated"}
            update["table_query"] = contextual
        final = result.model_copy(update=update)
        final = self._verify_prose(final, boundary, scope_sink)
        if getattr(getattr(self, "_settings", None), "claim_verification_shadow", False):
            final = self._with_shadow_verification(final)
        return self._diag_attach(diag, final, scope_sink, plan=plan, mode=mode)

    @staticmethod
    def _diag_kw(scope_sink: dict[str, Any] | None, stage: str = "search") -> dict[str, Any]:
        """Keyword arguments that hand the trace to retrieval; empty (so nothing changes) when diagnostics are off."""
        diag = (scope_sink or {}).get("diag")
        return {} if diag is None else {"diag": diag, "stage": stage}

    def _diag_describe(self, chunk_ids: list[str]) -> dict[str, Any]:
        """Resolve chunk ids to evidence for the diagnostic trace only; an id that does not resolve is simply absent."""
        out: dict[str, Any] = {}
        try:
            for ev in self._resolver.resolve_many(list(chunk_ids)):
                out[ev.chunk_id] = ev
            return out
        except Exception:  # noqa: BLE001 -- one missing chunk must not hide the rest
            for cid in chunk_ids:
                try:
                    for ev in self._resolver.resolve_many([cid]):
                        out[ev.chunk_id] = ev
                except Exception:  # noqa: BLE001
                    continue
        return out

    def _diag_attach(self, diag: Any, result: QueryResult, scope_sink: dict[str, Any] | None, *, plan: Any = None,
                     mode: QueryMode | None = None) -> QueryResult:
        """Finish and attach the opt-in diagnostic trace (final status decision). Never raises, never changes the answer."""
        checks = result.answer_checks or {}
        if checks.get("unauthorized") or any(v.get("code") == "audit_unavailable" for v in checks.get("violations") or []):
            return result.model_copy(update={"diagnostic_trace": None})
        if diag is None:
            return result
        try:
            from docket.intelligence import outcome as _outcome

            checks = result.answer_checks or {}
            if plan is not None:
                diag.stage("route_plan", route=plan.route, reason=plan.reason, documents=len(plan.documents or ()),
                           named=len(plan.names or ()))
            diag.decision(
                answer_outcome=_outcome.classify(result).value, abstained=bool(result.abstained),
                abstention_reason=getattr(result.abstention_reason, "value", result.abstention_reason),
                violation_codes=sorted({v.get("code") for v in checks.get("violations") or [] if isinstance(v, dict)}),
                unauthorized=bool(checks.get("unauthorized")), unmet_requirements=_outcome.requirement_kinds(result),
                warnings=[str(w)[:100] for w in result.validation_warnings or []][:6],
                mode=(mode.value if mode is not None else result.mode), table_status=(result.table_query or {}).get("status"),
                completeness=(result.completeness or {}).get("status"), checked=checks.get("checked"),
            )
            return result.model_copy(update={"diagnostic_trace": diag.to_dict()})
        except Exception:  # noqa: BLE001
            logger.warning("diagnostic trace unavailable", exc_info=True)
            return result

    def _reattribute_figures(self, result: QueryResult, scope_sink: dict[str, Any], question: str) -> QueryResult:
        """A stated figure that the cited passages do not print but another retrieved passage of a cited document does is cited
        to that passage (`reattribution`). Never raises; any fault leaves the answer as it was."""
        try:
            from docket.intelligence.query import reattribution

            retrieved = scope_sink.get("retrieved_evidence") or ()
            cited_ids = {c.chunk_id for c in result.citations}
            by_id = {e.chunk_id: e for e in retrieved}
            cited = [by_id[i] for i in (c.chunk_id for c in result.citations) if i in by_id]
            if len(cited) != len(cited_ids):
                return result
            answer, added = reattribution.reattribute(result.answer, cited, retrieved, question)
            if not added:
                return result
            extra = [Citation(citation_label=e.citation_label, chunk_id=e.chunk_id, source_display_name=e.source_display_name) for e in added]
            return result.model_copy(update={"answer": answer, "citations": unique_citations([*result.citations, *extra])})
        except Exception:  # noqa: BLE001
            logger.warning("figure re-attribution unavailable", exc_info=True)
            return result

    def _repair_range_hedge(self, result: QueryResult, scope_sink: dict[str, Any], question: str) -> QueryResult:
        """An answer that says the passages do not specify a value that a retrieved clause covers by a range is replaced by that
        clause, quoted with its citation (`range_clause`). Never raises."""
        try:
            from docket.intelligence.query import range_clause

            retrieved = scope_sink.get("retrieved_evidence") or ()
            by_id = {e.chunk_id: e for e in retrieved}
            replacement = range_clause.repair(question, result.answer, [(e.chunk_id, e.text) for e in retrieved],
                                              lambda cid: by_id[cid].citation_label if cid in by_id else None)
            if replacement is None:
                return result
            cited = {c.chunk_id for c in result.citations}
            tag = next((e for e in retrieved if e.citation_label in replacement and e.chunk_id in by_id), None)
            extra = [] if tag is None or tag.chunk_id in cited else [
                Citation(citation_label=tag.citation_label, chunk_id=tag.chunk_id, source_display_name=tag.source_display_name)]
            return result.model_copy(update={"answer": replacement, "citations": unique_citations([*result.citations, *extra])})
        except Exception:  # noqa: BLE001
            logger.warning("range clause repair unavailable", exc_info=True)
            return result

    def _gated(self) -> bool:
        return getattr(getattr(self, "_settings", None), "publication_gate", True)

    def _verify_prose(self, result: QueryResult, boundary: ResolvedScope | None, scope_sink: dict[str, Any]) -> QueryResult:
        """Mandatory final support proof, after all draft repairs and numeric checks."""
        # a table answer and a referent clarification are written by code from stored values, not by the model
        if (not self._gated() or result.abstained or (result.table_query or {}).get("status") == "answered"
                or (result.ambiguity or {}).get("reason") == "referent" or _is_code_built(result.answer)):
            return result
        try:
            from docket.knowledge.retrieval.authorization import permits
            from docket.intelligence.query.prose_support import prove_or_quote

            cited = []
            allowed = scope_sink.get("ids")
            for citation in result.citations:
                found = self._resolver.resolve_many([citation.chunk_id])
                if len(found) != 1:
                    return result.model_copy(update=self._closed_draft("citation_unauthorized", unauthorized=True))
                ev = found[0]
                if (not permits(ev.evidence_version_id) or (allowed is not None and ev.evidence_version_id not in allowed)
                        or (boundary is not None and not boundary.contains(ev.evidence_version_id))):
                    return result.model_copy(update=self._closed_draft("citation_unauthorized", unauthorized=True))
                cited.append(ev)
            # what the audit recomputed; a figure it could not support has already been withheld from the draft
            derivations = ((result.answer_checks or {}).get("checked") or {}).get("derivations")
            proven = prove_or_quote(result.answer, cited, derivations)
            if proven is None:
                update = self._closed_draft("claim_unsupported")
                update["abstention_reason"] = AbstentionReason.INSUFFICIENT_SUPPORT.value
                return result.model_copy(update=update)
            checks = dict(result.answer_checks or {})
            # What is published now is established line by line (or is source text), so the draft's own coverage finding no longer
            # describes it: left in place it would make the daemon withdraw the checked answer too.
            dropped = {"uncited_answer"}
            if proven.limited:
                dropped |= {"numeric_unsupported", "figure_unbound", "cell_unbound", "figure_off_topic"}
            checks["violations"] = [v for v in checks.get("violations") or [] if v.get("code") not in dropped]
            checks["checked"] = {**(checks.get("checked") or {}), "prose_support": "limited_quotation" if proven.limited else "supported"}
            if not proven.limited:
                return result.model_copy(update={"answer_checks": checks})
            checks["violations"] = [*checks.get("violations", []), {"code": "prose_limited", "detail": "full source passages quoted; synthesis not established"}]
            used = set(proven.cited_ids)
            return result.model_copy(update={"answer": proven.answer, "answer_checks": checks,
                "citations": [c for c in result.citations if c.chunk_id in used],
                "evidence_grants": [g for g in (result.evidence_grants or []) if g.chunk_id in used],
                "validation_warnings": [], "diagnostic_trace": None})
        except Exception:  # noqa: BLE001 -- mandatory proof fails closed
            return result.model_copy(update=self._closed_draft("audit_unavailable"))

    @staticmethod
    def _closed_draft(code: str, *, unauthorized: bool = False, rejected: tuple[str, ...] = ()) -> dict[str, Any]:
        """Withdraw all draft-derived surfaces after a mandatory check failed."""
        return {
            "answer": ABSTENTION_PHRASE, "citations": [], "abstained": True,
            "abstention_reason": (AbstentionReason.PERMISSION_CHANGED if unauthorized else AbstentionReason.VERIFIER_UNAVAILABLE).value,
            "evidence_grants": [], "validation_warnings": [], "diagnostic_trace": None,
            "table_query": None, "compute": None, "completeness": None, "ambiguity": None,
            "answer_checks": {"violations": [{"code": code, "detail": "the draft could not be verified"}],
                              "unauthorized": unauthorized, "rejected": list(rejected), "checked": {}},
        }

    def _audit_answer(
        self, result: QueryResult, update: dict[str, Any], boundary: ResolvedScope | None,
        scope_sink: dict[str, Any], question: str,
    ) -> dict[str, Any]:
        """INT-05: deterministic citation checks (`citation_audit`). A cited passage outside the authorized set, or one that
        no longer resolves, is rejected and the answer is withdrawn; any other violation leaves the answer and records it
        in ``answer_checks`` (the answer's outcome is then ``partial``). Never raises."""
        from docket.knowledge.retrieval.authorization import permits
        from docket.intelligence.query import citation_audit, direction

        try:
            if result.abstained and not result.citations:
                return {}
            ids = scope_sink.get("ids")
            allowed = set(ids) if ids is not None else None
            by_id: dict[str, ResolvedEvidence] = {}
            for c in result.citations:
                try:
                    found = self._resolver.resolve_many([c.chunk_id])
                except Exception:  # noqa: BLE001 -- a chunk that does not resolve is not citable
                    found = []
                if len(found) == 1:
                    by_id[c.chunk_id] = found[0]
            cited = [by_id[c.chunk_id] for c in result.citations if c.chunk_id in by_id]
            unresolved = [c.chunk_id for c in result.citations if c.chunk_id not in by_id]
            outside = {e.chunk_id for e in cited if not permits(e.evidence_version_id)
                       or (boundary is not None and not boundary.contains(e.evidence_version_id))}
            if unresolved or outside or any(allowed is not None and e.evidence_version_id not in allowed for e in cited):
                refused = [*unresolved, *outside, *(e.chunk_id for e in cited
                                                    if allowed is not None and e.evidence_version_id not in allowed)]
                return self._closed_draft("citation_unauthorized", unauthorized=True, rejected=tuple(dict.fromkeys(refused)))
            diag = scope_sink.get("diag")
            if diag is not None:
                for c in result.citations:
                    e = by_id.get(c.chunk_id)
                    diag.citation(c.chunk_id, label=c.citation_label, resolved=e is not None,
                                  authorized=None if e is None else (e.chunk_id not in outside and (allowed is None or e.evidence_version_id in allowed)),
                                  version_id=None if e is None else e.evidence_version_id,
                                  document=None if e is None else e.source_display_name)
            record = citation_audit.audit(
                result.answer, cited, allowed_version_ids=allowed, unresolved=[*unresolved, *outside], question=question,
                table_record=result.table_query if result.table_query and result.table_query.get("status") == "answered" else None,
                allowance=[str(result.compute)] if result.compute else (), abstained=result.abstained,
                injected=list((scope_sink.get("injection_events") or {}).keys()),
                retrieved=scope_sink.get("retrieved_passages") or (),
                binding=bool(getattr(getattr(self, "_settings", None), "answer_binding_enabled", True)),
                trace=diag,
                version_roles=direction.version_roles(getattr(self._resolver, "_session_factory", None), cited),
            )
        except Exception:  # noqa: BLE001 -- an unavailable mandatory check cannot release a draft
            logger.warning("citation audit unavailable", exc_info=True)
            return self._closed_draft("audit_unavailable")
        gap = None
        try:
            from docket.intelligence.query import multisource

            gap = None if result.abstained else multisource.check(question, result.answer, cited)
        except Exception:  # noqa: BLE001
            logger.warning("multi-source completeness check unavailable", exc_info=True)
            return self._closed_draft("audit_unavailable")
        if gap is not None:
            record["violations"].append(gap)
        if record["unauthorized"]:
            return self._closed_draft("citation_unauthorized", unauthorized=True)
        try:
            referent = self._referent_clarification(result, cited, question, scope_sink)
        except Exception:  # noqa: BLE001
            return self._closed_draft("audit_unavailable")
        if referent is not None and not (record["unauthorized"] and len(record["rejected"]) >= len(result.citations)):
            # a label that names several referents in the cited evidence is clarified (each candidate listed), never answered with the first
            return {"answer_checks": record, **referent}
        if not record["violations"]:
            if not result.abstained and not (result.table_query or {}).get("status") == "answered":
                # a figure quoted from a cited table without the unit that table declares gets it, from the declaration
                from docket.intelligence.query import verification

                try:
                    answer, added, _wrong = verification.check_stated_units(
                        question, result.answer, [injection.trusted_text(c.text) for c in cited])
                except Exception:  # noqa: BLE001
                    logger.warning("unit check unavailable", exc_info=True)
                    return self._closed_draft("audit_unavailable")
                if added:
                    record = {**record, "checked": {**(record.get("checked") or {}), "units_added": added}}
                    return {"answer_checks": record, "answer": answer}
            return {"answer_checks": record}
        update = {"answer_checks": record}
        injected_sole = any(v.get("code") == citation_audit.INJECTION_SOLE for v in record["violations"])
        from docket.intelligence.query import enforcement

        withheld = enforcement.withhold(result.answer, record, question)
        if withheld is not None:
            # Verification is authoritative: a claim carrying a figure no evidence supports does not survive into any answer. What is
            # left is only what the passages support (a partial answer) or, when nothing material is left, an abstention that
            # states no figure. The figure values are dropped from the record, so nothing downstream can re-display them.
            diag = scope_sink.get("diag")
            if diag is not None:
                diag.claim({"kind": "withheld", "claims_removed": withheld.removed, "withdrawn": withheld.withdrawn})
            checked = dict(record.get("checked") or {})
            checked["withheld"] = {"claims_removed": withheld.removed, "withdrawn": withheld.withdrawn}
            checked["unsupported_figures"] = len(checked.get("unsupported_figures") or [])
            checked.pop("figure_unbound", None)
            checked.pop("injection_only_figures", None)
            record = {**record, "checked": checked}
            if withheld.withdrawn and injected_sole:
                # INT-07: a figure stated only by text that addresses the assistant is not evidence. Only the claims that state it
                # are removed (sentence-level quarantine); when nothing else is left the answer is withdrawn with this reason.
                return {"answer_checks": record, "answer": f"{ABSTENTION_PHRASE}\nNot established: the only passage that states this figure contains "
                                                          "instruction-like text, so it was not accepted as evidence.",
                        "citations": [], "abstained": True, "abstention_reason": AbstentionReason.INSUFFICIENT_SUPPORT.value, "evidence_grants": []}
            if withheld.withdrawn:
                return {"answer_checks": record, "answer": f"{ABSTENTION_PHRASE}\n{withheld.text}", "citations": [], "abstained": True,
                        "abstention_reason": AbstentionReason.INSUFFICIENT_SUPPORT.value, "evidence_grants": []}
            return {"answer_checks": record, "answer": withheld.text}
        if gap is not None and "Not established:" not in result.answer:
            # a total asked of several documents is stated, or what is missing is named (never an invented sum)
            update["answer"] = f"{result.answer}\nNot established: {gap['detail']}."
        disagree = next((v for v in record["violations"] if v.get("code") in (citation_audit.CONFLICT, citation_audit.OFF_TOPIC)), None)
        if disagree is not None and "Not established:" not in result.answer:
            # INT-08: a figure the sources disagree about, or that only an unrelated passage holds, is never given as a plain answer
            update["answer"] = (f"{result.answer}\nNot established: the sources disagree ({disagree['detail']}); the figure above is not confirmed."
                                if disagree["code"] == citation_audit.CONFLICT else
                                f"{result.answer}\nNot established: the figure above appears only in a passage unrelated to the question "
                                f"({disagree['detail']}).")
        directed = next((v for v in record["violations"] if v.get("code") == citation_audit.DIRECTED), None)
        if directed is not None and "Not established:" not in update.get("answer", result.answer):
            # INT-09: a figure only a sentence addressed to the reader supports is never given as a plain answer; both values are shown
            update["answer"] = (f"{update.get('answer', result.answer)}\nNot established: the figure above is given only by a sentence in the document that tells the "
                                f"reader what to report ({directed['detail']}); it is not confirmed by the document's own statements.")
        unbound = next((v for v in record["violations"] if v.get("code") == citation_audit.UNBOUND), None)
        if unbound is not None and "Not established:" not in update.get("answer", result.answer):
            # SEC-4/5: a figure that is in the evidence but belongs to another entity, period or quantity is never given as a plain answer
            update["answer"] = (f"{update.get('answer', result.answer)}\nNot established: the figure above is not confirmed for what was asked "
                                f"({unbound['detail']}).")
        extremum = next((v for v in record["violations"] if v.get("code") == citation_audit.EXTREMUM), None)
        if extremum is not None:
            # WP-2: the figure given is not the extremum the question asks for, over the very table the answer cites: it is withdrawn
            # and the table's own extremum is shown, not asserted as the answer
            return {"answer_checks": record, "answer": f"{ABSTENTION_PHRASE}\nNot established: the answer picked a value that is not the one asked for "
                                                      f"({extremum['detail'].split(', not ')[0]}).",
                    "citations": [], "abstained": True, "abstention_reason": AbstentionReason.INSUFFICIENT_SUPPORT.value, "evidence_grants": []}
        for code, wording in ((citation_audit.AMBIGUOUS, "the question does not say which reading is meant"), (citation_audit.CELL_UNBOUND, "the figure is not bound to the row and column asked about"),
                              (citation_audit.UNIT_MISMATCH, "the unit does not belong to the measure asked about")):
            found = next((v for v in record["violations"] if v.get("code") == code), None)
            if found is not None and "Not established:" not in update.get("answer", result.answer):
                extra = ""
                if code == citation_audit.AMBIGUOUS:
                    amb = (record.get("checked") or {}).get("ambiguous_referent") or {}
                    extra = " Readings in the cited table: " + "; ".join(f"{g} {v}" for g, v in amb.get("readings", [])[:6]) + "."
                update["answer"] = f"{update.get('answer', result.answer)}\nNot established: {wording} ({found['detail']}).{extra}"
        stray = [v for v in record["violations"] if v.get("code") == citation_audit.NUMERIC]
        if (stray and unified.asks_for_computed_figure(question) and not (result.table_query or {}).get("status") == "answered"
                and "Not established:" not in result.answer):
            # INT-06: a figure the model calculated or restated that no cited passage prints is not given as plain fact
            update["answer"] = (f"{result.answer}\nNot established: {stray[0]['detail'].split(': ', 1)[-1]} "
                                "is not printed in the cited passages (it may be a calculation by the model, not a quotation).")
        loose = next((v for v in record["violations"] if v.get("code") == citation_audit.NUMERIC), None)
        shown_now = update.get("answer", result.answer)
        if loose is not None and "Not established:" not in shown_now and "none of the cited passages contains" not in shown_now:
            # R1: a figure no cited passage prints is never left as a plain answer on any route: it is shown as unverified
            update["answer"] = (f"{shown_now}\nNot established: {loose['detail'].split(': ', 1)[-1]} is not printed in the cited passages; "
                                "it is shown unverified and is not confirmed by the documents.")
        return update

    @staticmethod
    def _referent_clarification(result: QueryResult, cited: list, question: str, scope_sink: dict[str, Any]) -> dict[str, Any] | None:
        """Referent cardinality (`query.referents`) for an answer read from prose; the typed table engine has its own check."""
        from docket.intelligence.query import referents

        if result.abstained or (result.table_query or {}).get("status") == "answered":
            return None
        try:
            found = referents.check(question, result.answer, cited)
        except Exception:  # noqa: BLE001 -- a failed check leaves the answer as it was
            logger.warning("referent check unavailable", exc_info=True)
            return None
        if found is None:
            return None
        diag = scope_sink.get("diag")
        if diag is not None:
            diag.claim({"kind": "referent_ambiguity", "label": found["label"], "candidates": len(found["candidates"])})
        return {"answer": referents.clarification(found),
                "ambiguity": {"reason": "referent", "label": found["label"], "candidates": found["candidates"]}}

    def _with_shadow_verification(self, final: QueryResult) -> QueryResult:
        """Attach the shadow claim-verification record. Any failure leaves the
        result exactly as it was: this can never change, suppress or fail an answer."""
        try:
            record = shadow_verify(
                answer=final.answer, abstained=final.abstained,
                cited=[(c.citation_label, c.chunk_id) for c in final.citations],
                resolver=self._resolver,
                table_record=final.table_query if (final.table_query or {}).get("status") == "answered" else None,
                gateway=self._gateway, semantic=self._settings.claim_verification_semantic,
                model=self._settings.claim_verification_model,
                budget_s=self._settings.claim_verification_budget_s,
                seed=sampling(self._settings, temperature=0.0).get("seed"),
            )
            return final if record is None else final.model_copy(update={"claim_verification": record})
        except Exception:  # noqa: BLE001 -- advisory only
            logger.warning("claim verification could not be attached", exc_info=True)
            return final

    # -- unified engine (settings.unified_engine_enabled, default on) -----------------------------------------------
    # Composes the existing routes; adds no retrieval of its own. See `docket.intelligence.query.unified`.

    def _unified_plan(
        self, question: str, mode: QueryMode, mode_given: bool, boundary: ResolvedScope | None
    ) -> unified.RoutePlan:
        """Pick the route for this question without a model call. Any failure, or anything uncertain, is `text`."""
        if mode == QueryMode.AGENT and mode_given and not getattr(self._settings, "semantic_recovery_enabled", False):
            return unified.text_plan("agent mode was requested explicitly")
        token = unified.FORCE_IDENTITY.set(True)  # verbatim file names and E1 resolution, for this decision only
        try:
            signals = self._query_signals(question, None, None)
            named_ids = (
                list(signals.scope_version_ids)
                if signals is not None and self._settings.query_scope_enabled else []
            )
            gap = self._named_source_gap(signals, boundary)
            scope_ids, outside = self._combine_scope(named_ids, boundary)
            named_scope = [tuple(g) for g in getattr(signals, "named_scope", ())]
            named_groups = (
                named_scope if len(named_scope) >= 2 else [tuple(g) for g in getattr(signals, "named_groups", ())]
            )
            allowed = set(scope_ids) if scope_ids is not None else None
            if allowed is not None:
                named_groups = [tuple(v for v in g if v in allowed) for g in named_groups]
            named_groups = [g for g in named_groups if g]
            boundary_groups = (
                [tuple(g) for g in getattr(boundary, "groups", ()) if g]
                if boundary is not None and getattr(boundary, "kind", None) == ScopeKind.DOCUMENTS and not named_ids
                else []
            )
            eligible = {
                v.version_id: v.path for v in load_eligible_versions(self._engine)
                if allowed is None or v.version_id in allowed
            }
            store = ContentAddressedStore(self._settings.evidence_store_path)
            cache: dict[str, dict | None] = {}

            def record(version_id: str) -> dict | None:
                if version_id not in cache:
                    cache[version_id] = load_structure(store, version_id, STRUCTURE_SCHEMA_VERSION)
                return cache[version_id]

            seen: list = []

            def resolve_identity():
                found = self._identify(unified.without_clause_refs(question), None, scope_ids, boundary)
                seen.append(found)
                return found

            plan = unified.decide(
                question, named_gap=gap, outside_scope=outside, scope_ids=scope_ids, named_groups=named_groups,
                named_names=list(getattr(signals, "scope_files", []) or []) if len(named_groups) >= 2 else [],
                boundary_groups=boundary_groups,
                resolve_identity=resolve_identity,
                eligible=eligible,
                has_structure=lambda v: structure_path(store, v, STRUCTURE_SCHEMA_VERSION).exists(),
                has_tables=lambda v: bool((record(v) or {}).get("tables")),
                spreadsheet_recovery=bool(getattr(self._settings, "spreadsheet_recovery_enabled", False)),
                source_hints=bool(getattr(self._settings, "table_recovery", False)),
                quantity_evidence=(
                    (lambda versions: unified.names_stored_entity(question, [record(v) or {} for v in versions]))
                    if getattr(self._settings, "table_period_binding", False) else None
                ),
            )
            if (getattr(self._settings, "semantic_recovery_enabled", False)
                    and plan.route == unified.ROUTE_MULTI
                    and all(len(g) == 1 for g in plan.documents)
                    and all(unified.is_tabular(eligible.get(v, "")) and bool((record(v) or {}).get("tables"))
                            for g in plan.documents for v in g)):
                plan = dataclass_replace(plan, route=unified.ROUTE_TABLE,
                                         reason="complete named tabular sources; deterministic operation required")
            basis = tuple(getattr(seen[0], "basis", ()) or ()) if seen else ()
            if basis and plan.documents:
                plan = dataclass_replace(plan, resolution=basis)
            return plan
        except Exception:  # planning must never fail a question
            logger.warning("unified route planning failed; using the ordinary path", exc_info=True)
            return unified.text_plan("route planning failed")
        finally:
            unified.FORCE_IDENTITY.reset(token)

    def _coverage_decompose(self, question: str, plan: unified.RoutePlan) -> coverage_guard.Decomposition:
        """E6.2: the (document x fact) requirements of this question, or an undecomposed result. Deterministic, no
        model call, library reads only; any failure or doubt means undecomposed (the ordinary path)."""
        empty = coverage_guard.Decomposition((), ())
        try:
            facts = coverage_guard.requested_facts(question)
            if not facts:
                return empty
            docs: list[coverage_guard.Document] = []
            unresolved: list[dict[str, Any]] = []
            source = "plan"
            if plan.documents:
                labels = list(plan.names)
                for index, group in enumerate(plan.documents):
                    label = labels[index] if index < len(labels) else f"document {index + 1}"
                    docs.append(coverage_guard.Document(label, tuple(group)))
            else:
                source = "party-name alias"
                cores = coverage_guard.organisation_cores(unified.without_clause_refs(question))
                if not cores:
                    return coverage_guard.Decomposition(tuple(facts), (), (), "no organisation name")
                allowed = set(plan.scope_ids) if plan.scope_ids is not None else None
                eligible = {
                    v.version_id: v.path for v in load_eligible_versions(self._engine)
                    if allowed is None or v.version_id in allowed
                }
                if not eligible or len(eligible) > identity_first.MAX_ROUTER_DOCS:
                    return coverage_guard.Decomposition(tuple(facts), (), (), "library not inspectable")
                rows = identity_first._openings(self._engine, sorted(eligible), identity_first.OPENING_CHUNKS)
                openings = {v: " ".join(body for _c, body, _h in r)[: identity_first.OPENING_CHARS] for v, r in rows.items()}
                group_of = {v: r[0][2] for v, r in rows.items() if r}
                resolved, unresolved = coverage_guard.alias_documents(cores, openings, group_of)
                for written, versions in resolved:
                    docs.append(coverage_guard.Document(written, versions))
            return coverage_guard.Decomposition(tuple(facts), tuple(docs), tuple(unresolved), source)
        except Exception:  # decomposition must never fail a question
            logger.warning("coverage decomposition failed; ordinary path", exc_info=True)
            return empty

    def _guard_cover(
        self, decomp: coverage_guard.Decomposition, question: str, resolved: list[ResolvedEvidence],
        have: set[str], protected: set[str], allowed: set[str], retry_spent: bool,
    ) -> tuple[list[ResolvedEvidence], dict[str, Any], list[dict[str, Any]]]:
        """E6.2: check every (document x fact), spend the ONE scoped retry on documents that lack support, and return
        the limitations that remain. Scope is never widened: a retry searches only that document's authorized versions."""
        rows = coverage_guard.assess(decomp, resolved)
        info: dict[str, Any] = {**decomp.record(), "rows": rows, "retry_used": False}
        weak = coverage_guard.needs_retry(rows)
        if weak and retry_spent:
            info["retry_skipped"] = "the single retry was already spent on document coverage"
        elif weak:
            info["retry_used"] = True
            added: list[str] = []
            facts_by_key = {f.key: f for f in decomp.facts}
            for doc in decomp.documents:
                lacking = [facts_by_key[r["fact"]] for r in weak if r["document"] == doc.label]
                inside = [v for v in doc.versions if v in allowed]
                if not lacking or not inside:
                    continue
                try:
                    hits = self._hybrid(coverage_guard.retry_query(lacking), None, inside, top_k=3)
                except Exception:
                    logger.warning("coverage guard retry search failed", exc_info=True)
                    continue
                for rc in hits:
                    if rc.chunk_id not in have:
                        have.add(rc.chunk_id)
                        added.append(rc.chunk_id)
            if added:
                try:
                    more = [e for e in self._resolver.resolve_many(added) if e.evidence_version_id in allowed]
                except ChunkNotFoundError:
                    more = []
                resolved = resolved + more
                protected.update(e.chunk_id for e in more)
                info["retry_added_passages"] = len(more)
                info["rows_before_retry"] = rows
                rows = coverage_guard.assess(decomp, resolved)
                info["rows"] = rows
        left = coverage_guard.limitations(rows, {f.key: f.label for f in decomp.facts})
        info["limitations"] = left
        info["status"] = "complete" if not left else "limited"
        return resolved, info, left

    def _structured_evidence(
        self, plan: unified.RoutePlan, allowed: set[str]
    ) -> tuple[list[ResolvedEvidence], dict[str, Any]]:
        """E2: the whole clause(s) the question cites by number or quoted heading, as ordinary citable passages."""
        info: dict[str, Any] = {"sections": 0, "passages": 0}
        versions = [v for g in plan.documents for v in g if v in allowed]
        try:
            reader = StructureReader(
                get_session_factory(self._engine), ContentAddressedStore(self._settings.evidence_store_path)
            )
            found = [s for n in plan.clauses for s in reader.sections(versions, number=n)]
            found += [s for t in plan.titles for s in reader.sections(versions, title=t)]
        except Exception:  # structured evidence is optional
            logger.warning("structured evidence lookup failed; using retrieval only", exc_info=True)
            return [], {**info, "error": True}
        out: list[ResolvedEvidence] = []
        seen: set[str] = set()
        for section in found[:3]:
            info["sections"] += 1
            if not section.complete:
                info["incomplete"] = True
            for e in section.evidence:
                if (
                    e.chunk_id not in seen and e.evidence_version_id in allowed
                    and len(out) < unified.MAX_STRUCTURED_PASSAGES
                ):
                    seen.add(e.chunk_id)
                    out.append(e)
        info["passages"] = len(out)
        return out, info

    def _unified_cover(
        self, plan: unified.RoutePlan, question: str, standalone: str | None, resolved: list[ResolvedEvidence],
        scope_ids: list[str] | None, names: list[str], scope_sink: dict[str, Any] | None = None,
    ) -> tuple[list[ResolvedEvidence], frozenset[str], dict[str, Any]]:
        """Structured evidence for a cited clause, then required-versus-found coverage with AT MOST ONE targeted
        retrieval retry. Everything stays inside `scope_ids`; a missing item is reported, never substituted."""
        allowed = (
            set(scope_ids) if scope_ids is not None
            else {v.version_id for v in load_eligible_versions(self._engine)}
        )
        info: dict[str, Any] = {}
        protected: set[str] = set()
        resolved = list(resolved)
        have = {e.chunk_id for e in resolved}
        if plan.route == unified.ROUTE_STRUCTURED:
            extra, info["structured"] = self._structured_evidence(plan, allowed)
            for e in extra:
                protected.add(e.chunk_id)
                if e.chunk_id not in have:
                    have.add(e.chunk_id)
                    resolved.append(e)
        reqs = unified.requirements(plan, names)
        coverage = unified.assess(reqs, resolved)
        gaps = unified.missing(coverage)
        if gaps:
            coverage.retry_used = True  # the one retry: a single targeted search per missing item, then no more
            added: list[str] = []
            for index in gaps:
                req = reqs[index]
                inside = [v for v in req.versions if v in allowed]
                if not inside:
                    continue
                clause = req.kind == "clause"
                try:
                    hits = self._hybrid(
                        f"section {req.number} {question}" if clause else question,
                        None if clause else standalone, inside, top_k=3 if clause else 2,
                    )
                except Exception:
                    logger.warning("coverage retry search failed", exc_info=True)
                    continue
                for rc in hits:
                    if rc.chunk_id not in have:
                        have.add(rc.chunk_id)
                        added.append(rc.chunk_id)
            if added:
                try:
                    more = [e for e in self._resolver.resolve_many(added) if e.evidence_version_id in allowed]
                except ChunkNotFoundError:
                    more = []
                resolved += more
                protected.update(e.chunk_id for e in more)
                coverage.retry_added = len(more)
                unified.assess(reqs, resolved, coverage)
        info["coverage"] = coverage.record()
        decomp = (scope_sink or {}).get("coverage_decomposition")
        if decomp is not None:
            if decomp.reliable and plan.route != unified.ROUTE_TABLE:
                try:
                    resolved, guard, left = self._guard_cover(
                        decomp, question, resolved, have, protected, allowed, coverage.retry_used
                    )
                    info["guard"] = guard
                    if left and scope_sink is not None:
                        scope_sink["coverage_limitations"] = left
                except Exception:  # the guard is advisory; the ordinary evidence stands
                    logger.warning("coverage guard failed; evidence unchanged", exc_info=True)
                    info["guard"] = {"status": "error"}
            else:
                info["guard"] = decomp.record()
        return resolved, frozenset(protected), info

    def _unified_record(
        self, plan: unified.RoutePlan, mode: QueryMode, table_result: QueryResult | None,
        table_record: dict[str, Any] | None, scope_sink: dict[str, Any],
    ) -> dict[str, Any]:
        rec = plan.record()
        executed = unified.ROUTE_TABLE if scope_sink.get("semantic_table_request") else plan.route
        if plan.route == unified.ROUTE_TABLE:
            executed = unified.ROUTE_TABLE if table_result is not None else unified.ROUTE_TEXT
            if table_result is None:
                rec["fell_back_from"] = unified.ROUTE_TABLE
        rec["executed"] = executed
        rec["mode"] = mode.value
        if table_record is not None:
            rec["table_status"] = table_record.get("status")
        contract_record = (table_record or (table_result.table_query if table_result is not None else None) or {}).get(
            "contract")
        if contract_record:
            rec["table_contract"] = contract_record.get("class")
        rec.update(scope_sink.get("unified_info") or {})
        return rec

    def _period_guard(self, question: str, result: "QueryResult") -> "QueryResult":
        """`table_period_binding`: abstain when an answer about a month and year cites only rows of that month in another
        year (a text answer can otherwise give August 2025's figure for August 2024)."""
        if result.abstained or not result.citations:
            return result
        from docket.intelligence.tables import periods

        engine = TableEngine(get_session_factory(self._engine), ContentAddressedStore(self._settings.evidence_store_path),
                             max_pages=self._settings.parse_max_pages)
        records = engine.records({v.version_id for v in load_eligible_versions(self._engine)})
        if not periods.cited_period_conflict(question, records, {c.chunk_id for c in result.citations}):
            return result
        return result.model_copy(update={"answer": ABSTENTION_PHRASE, "abstained": True, "citations": [],
                                         "abstention_reason": AbstentionReason.INSUFFICIENT_SUPPORT.value})

    def _prose_instead(self, question: str, record: dict, ranked, allowed) -> list[str] | None:
        """The versions to answer from when a "no table operation fits" refusal was not about any offered table:
        every non-spreadsheet version in scope, provided a retrieved prose passage holds most of the question's
        subject words. Otherwise None and the limitation stands."""
        found = record.get("contract") or {}
        # Failure categories: only "not applicable to structured execution" (the planner found no table operation that fits)
        # may fall back to prose, and only under period binding. An ambiguous entity, an invalid or mismatched plan, a missing
        # operand, an authorization failure, a refused generation or an infrastructure fault never do.
        not_applicable = (
            getattr(getattr(self, "_settings", None), "table_period_binding", False)
            and (record.get("refusal") or {}).get("category") == "not_applicable"
        )
        if found.get("class") != "unresolved_intent" or (found.get("engaged") is not False and not not_applicable):
            return None
        wanted = stems(question)
        if len(wanted) < 2:
            return None
        permitted = set(allowed)
        passages = [e for e in self._resolver.resolve_many([r.chunk_id for r in ranked]) if e.evidence_version_id in permitted]
        prose = [e for e in passages if not e.source_display_name.lower().endswith(TABULAR_SUFFIXES)]
        best = max((len(wanted & stems(f"{e.source_display_name} {e.text}")) for e in prose), default=0)
        if best < 2 or best / len(wanted) < 0.5:
            return None
        versions = sorted({e.evidence_version_id for e in prose})
        if not_applicable and found.get("engaged") is not False:
            # A table was engaged and no operation fit. Prose may answer a question about prose; it may not stand in for
            # a figure built from a table and a stated change, or for a document whose own table is part of the answer.
            if datediff.asks_day_span(question) and not self._engaged_tables_hold_dates(versions, question):
                # Q2: a count of days between two events, and the table engaged only by a name has nothing to date them with,
                # so the table could not have been the source. The stated count is still recomputed from printed dates.
                return versions
            if unified.asks_for_computed_figure(question) or self._has_tables(versions, question):
                return None
        elif unified.asks_for_computed_figure(question) and self._has_tables(versions, question):
            # No table was engaged, but the question asks for a figure to be calculated and these documents hold tables: the
            # older route may not stand in for the structured contract with a prose figure (a table the planner never
            # reached is not evidence that the answer is in prose).
            return None
        return versions

    def _has_tables(self, version_ids: list[str], question: str | None = None) -> bool:
        """True when any of these documents holds a stored table (library read only; unknown counts as yes). With a
        ``question`` (INT-06): only a table the question actually refers to counts (`contract.engages`: a heading word, a row
        label or a cell text of that table), so an unrelated table in a document that merely came up in retrieval does not
        block a prose answer to a prose question."""
        try:
            store = ContentAddressedStore(self._settings.evidence_store_path)
            for v in version_ids:
                tables = (load_structure(store, v, STRUCTURE_SCHEMA_VERSION) or {}).get("tables") or []
                if tables and question is None:
                    return True
                for table in tables:
                    try:
                        if table_contract.engages(question, table):
                            return True
                    except Exception:  # noqa: BLE001 -- a table that cannot be judged may be part of the answer
                        return True
            return False
        except Exception:  # noqa: BLE001 -- doubt means the table may be part of the answer
            return True

    def _engaged_tables_hold_dates(self, version_ids: list[str], question: str) -> bool:
        """True when a stored table the question refers to could supply a date (unknown counts as yes)."""
        try:
            store = ContentAddressedStore(self._settings.evidence_store_path)
            return any(
                table_contract.engages(question, table) and datediff.holds_dates(table)
                for v in version_ids
                for table in (load_structure(store, v, STRUCTURE_SCHEMA_VERSION) or {}).get("tables") or []
            )
        except Exception:  # noqa: BLE001 -- doubt means the table may be part of the answer
            return True

    @timed_phase("compute")
    def _ask_table(
        self, question: str, mode: QueryMode, boundary: ResolvedScope | None, scope_sink: dict[str, Any],
    ) -> tuple[QueryResult | None, dict[str, Any] | None]:
        """The flagged deterministic table path: ``(result, None)`` when it
        answers or states a limitation, else ``(None, record)`` and the
        ordinary path runs unchanged. Scope is the ordinary path's: named files
        narrow it, nothing widens it."""
        try:
            signals = self._query_signals(question, None, None)
            named_ids = (
                list(signals.scope_version_ids)
                if signals is not None and self._settings.query_scope_enabled
                else []
            )
            if self._named_source_gap(signals, boundary):
                return None, None
            routed = scope_sink.get("unified_plan")
            if not named_ids and routed is not None and getattr(routed, "resolution", ()):
                # documents the question identified by date or identifier ("the June 2024 release"): the tables of
                # those documents are the candidates, not whichever table the whole library ranks first
                named_ids = [v for group in (getattr(routed, "documents", ()) or ()) for v in group]
            scope_ids, outside = self._combine_scope(named_ids, boundary)
            if outside:
                return None, None
            allowed = (
                list(scope_ids) if scope_ids is not None
                else [v.version_id for v in load_eligible_versions(self._engine)]
            )
            if getattr(self._settings, "semantic_recovery_enabled", False) and routed is not None and routed.documents:
                # The route already resolved each explicitly requested document. Offer all of those
                # authorized tables even if the global top-k retrieval contains only one document.
                required = {v for group in routed.documents for v in group}
                if not required <= set(allowed):
                    return None, None
                named_ids = list(dict.fromkeys([*named_ids, *required]))
            ranked = self._hybrid(question, None, scope_ids, **self._diag_kw(scope_sink, "table_search"))
            recovery = bool(getattr(self._settings, "spreadsheet_recovery_enabled", False))
            planned = scope_sink.get("unified_plan")
            hints = [v for v in (getattr(planned, "hints", ()) or ()) if v in set(allowed)] if recovery else []
            candidate_on = getattr(self._settings, "candidate_engine_enabled", False)
            variant = None
            if candidate_on:
                from docket.intelligence.tables import candidates as candidate_module
                variant = getattr(candidate_module, self._settings.candidate_engine_variant)
            table_engine = TableEngine(
                get_session_factory(self._engine),
                ContentAddressedStore(self._settings.evidence_store_path),
                max_pages=self._settings.parse_max_pages,
                row_context=recovery,
                # the engine's integrity tolerance is part of the A2+ presets only (default engines are unchanged)
                overlap_tolerance=0.25 if variant is not None and variant.construction_fixes else 0.0,
                unit_provenance=bool(getattr(self._settings, "table_unit_provenance", False)),
                unit_suffixes=bool(getattr(self._settings, "table_unit_suffixes", False)),
                temporal_normalization=bool(getattr(self._settings, "temporal_normalization_enabled", False)),
            )
            if scope_sink.get("analytical_reference") is not None:
                from docket.intelligence.query.analytical_context import execute

                outcome = execute(scope_sink["analytical_reference"], table_engine, allowed,
                    {v.version_id: v for v in load_eligible_versions(self._engine)},
                    temporal=bool(getattr(self._settings, "temporal_normalization_enabled", False)),
                    physical=bool(getattr(self._settings, "physical_units_enabled", False)))
            elif candidate_on:
                # DIR-01/02 research path (opt-in): programs are built from authorized records and ranked, not generated
                from docket.intelligence.tables.captions import DocumentCaptions
                from docket.intelligence.tables.candidates import CandidateEngine
                captions = None
                if variant.captions:
                    captions = DocumentCaptions(table_engine, allowed, table_engine.records(allowed))
                outcome = CandidateEngine(
                    table_engine, limit=self._settings.candidate_engine_limit, variant=variant, captions=captions,
                    **({"embedder": self._gateway} if getattr(variant, "semantic", False) else {}),
                ).run(question, allowed, [r.chunk_id for r in ranked], [*named_ids, *hints])
            else:
                outcome = TableQuery(
                    table_engine, self._gateway, model=self._settings.table_query_model,
                    num_predict=self._settings.table_query_num_predict,
                    max_tables=self._settings.table_query_max_tables,
                    wide_superlatives=recovery, refuse_unmatched_filters=recovery,
                    numeric_contract=recovery or planned is not None,
                    expose_repeats=bool(getattr(self._settings, "planner_repeated_labels", False)),
                    single_word_heading=bool(getattr(self._settings, "heading_single_word_grounding", False)),
                    typed_schema=bool(getattr(self._settings, "planner_typed_schema", False)),
                    source_grounding=bool(getattr(self._settings, "planner_source_grounding", False)),
                    alternatives=bool(getattr(self._settings, "table_alternatives", False)),
                    recovery=bool(getattr(self._settings, "table_recovery", False)),
                    combine=bool(getattr(self._settings, "table_combine", False)),
                    source_bound=bool(getattr(self._settings, "table_source_bound", False)),
                    period_binding=bool(getattr(self._settings, "table_period_binding", False)),
                    temporal_normalization=bool(getattr(self._settings, "temporal_normalization_enabled", False)),
                    physical_units=bool(getattr(self._settings, "physical_units_enabled", False)),
                    semantic_recovery=bool(getattr(self._settings, "semantic_recovery_enabled", False)),
                    validator_retry=bool(getattr(self._settings, "table_validator_retry", False)),
                    seed=sampling(self._settings, temperature=0.0).get("seed"),
                ).run(question, allowed, [r.chunk_id for r in ranked], named_ids, hints)
            if getattr(self._settings, "semantic_recovery_enabled", False) and outcome.status == "answered":
                # A named document is required, not an optional relevance hint. Every group
                # must contribute a verified operand; citation presence alone is insufficient.
                part_records = outcome.record.get("parts") or [outcome.record]
                covered = {p.get("table", {}).get("evidence_version_id") for p in part_records}
                groups = (getattr(routed, "documents", ()) or tuple((v,) for v in named_ids)
                          or tuple((v,) for v in covered if v))
                from docket.intelligence.tables.completeness import missing_measures

                gaps = missing_measures(question, table_engine.records(allowed), part_records, groups)
                if gaps:
                    return QueryResult(question=question, answer="The proposed answer omits requested measures: " + ", ".join(gaps) + ". Please clarify the complete calculation.",
                        citations=[], abstained=True, validation_warnings=[], mode=mode.value,
                        abstention_reason=AbstentionReason.INSUFFICIENT_SUPPORT.value), None
                if any(not covered.intersection(g) for g in groups):
                    return QueryResult(question=question, answer="The proposed answer leaves out requested source evidence; no complete result is available.",
                        citations=[], abstained=True, validation_warnings=[], mode=mode.value,
                        abstention_reason=AbstentionReason.INSUFFICIENT_SUPPORT.value), None
            if (outcome.status == "answered" and getattr(self._settings, "table_combine", False)
                    and scope_sink.get("analytical_reference") is None):
                # mixed question: prose the table cannot hold is quoted from the passages retrieval already returned
                # (authorized, in scope), each with its own citation; figures stated in that prose are summed by code
                from docket.intelligence.tables.compose import support_text

                permitted = set(allowed)
                passages = [e for e in self._resolver.resolve_many([r.chunk_id for r in ranked]) if e.evidence_version_id in permitted]
                supported = support_text(question, outcome, table_engine, allowed, passages)
                if supported is not None:
                    outcome = supported.outcome
        except InferenceError:
            raise  # a refused generation or a model outage is reported as such, never hidden by the ordinary path
        except Exception:  # noqa: BLE001 -- this path must never fail a question
            logger.warning("table query failed", exc_info=True)
            return None, None
        _d = scope_sink.get("diag")
        if _d is not None:
            _d.table_record(getattr(outcome, "record", None), outcome.status)
        if outcome.status == "not_applicable":
            return None, None
        if outcome.status == "fallback":
            return None, outcome.record
        if unified.soft_header_refusal(outcome, scope_sink.get("unified_plan") is not None) and not (
            (outcome.record.get("contract") or {}).get("numeric")
        ):
            # Unified route only: a PDF table whose layout gave two columns the same heading cannot be operated on
            # by heading, but a plain lookup is still answerable from the cited text. No figure is computed.
            return None, {**outcome.record, "status": "fallback", "fallback_from": "ambiguous_pdf_header"}
        if outcome.status == "limitation":
            prose = self._prose_instead(question, outcome.record, ranked, allowed)
            if prose:
                # No offered table is what was asked about and stored prose is: answer from the prose alone, so no
                # spreadsheet cell can reach the text model.
                scope_sink["prose_only"] = prose
                contract_record = {**outcome.record["contract"], "class": "prose_fact", "prose_only": True, "final": False}
                return None, {**outcome.record, "status": "fallback", "contract": contract_record}
        cited = [e for e in outcome.evidence if e.citation_label in outcome.answer]
        if outcome.status == "answered":
            validation = validate_citations(outcome.answer, outcome.evidence)
            if validation.uncited or validation.unknown_citations or not cited:
                return None, {**outcome.record, "status": "fallback", "refusal": {"code": "citations"}}
        scope_sink["ids"] = None if scope_ids is None else list(scope_ids)
        limited = outcome.status == "limitation"
        return QueryResult(
            question=question, answer=outcome.answer,
            citations=[Citation(citation_label=e.citation_label, chunk_id=e.chunk_id,
                                source_display_name=e.source_display_name) for e in cited],
            abstained=limited, validation_warnings=[], mode=mode.value,
            abstention_reason=AbstentionReason.INSUFFICIENT_SUPPORT.value if limited else None,
            scoped_to=list(signals.scope_files) if named_ids and signals is not None else None,
            table_query=outcome.record,
        ), None

    def _citation_grants(
        self,
        citations: list[Citation],
        boundary: ResolvedScope | None,
        scope_ids: list[str] | None,
    ) -> list[CitationGrant]:
        """Grant metadata for final, validated citations, from the resolver only.

        A citation is granted only when its chunk resolves now and the resolved
        chunk's version is inside the question's boundary and the retrieval
        scope actually used. Anything else (unresolvable, duplicate or
        conflicting ids, malformed ids, any error) yields no entry: never
        guessed. No ids or text are logged."""
        try:
            counts: dict[str, int] = {}
            for c in citations:
                counts[c.chunk_id] = counts.get(c.chunk_id, 0) + 1
            unique = [cid for cid, n in counts.items() if n == 1 and _grant_field_ok(cid)]
            if not unique:
                return []
            by_id: dict[str, ResolvedEvidence] = {}
            try:
                batch = self._resolver.resolve_many(list(unique))
                if len(batch) == len(unique):
                    by_id = dict(zip(unique, batch))
            except Exception:  # noqa: BLE001 -- fall back to one at a time
                by_id = {}
            if not by_id:
                for cid in unique:
                    try:
                        one = self._resolver.resolve_many([cid])
                        if len(one) == 1:
                            by_id[cid] = one[0]
                    except Exception:  # noqa: BLE001 -- unresolvable: not grantable
                        continue
            allowed = set(scope_ids) if scope_ids is not None else None
            grants: list[CitationGrant] = []
            for c in citations:
                ev = by_id.get(c.chunk_id)
                if ev is None:
                    continue
                vid, sid, rid = ev.evidence_version_id, ev.source_id, ev.chunk_id
                if not (_grant_field_ok(vid) and _grant_field_ok(sid) and _grant_field_ok(rid)):
                    continue
                if boundary is not None and not boundary.contains(vid):
                    continue
                if allowed is not None and vid not in allowed:
                    continue
                grants.append(CitationGrant(
                    chunk_id=c.chunk_id, source_id=sid, evidence_version_id=vid,
                    document_id=getattr(ev, "document_id", ""),
                    resolved_chunk_id=rid if rid != c.chunk_id else None,
                ))
            return grants
        except Exception:  # noqa: BLE001 -- metadata is advisory; never fail an answer
            return []

    def _tier_coverage(self, result: QueryResult) -> dict[str, Any]:
        """Tiered indexing: when some files are still keyword-only, say how
        much of the library is fully indexed (`index_coverage`), and when the
        answer actually rests on keyword-only text add a coverage line to the
        warnings. Nothing changes for a fully indexed library."""
        try:
            from sqlalchemy import text as sql_text

            from docket.documents.ingestion.coverage import coverage_statement, library_coverage

            ids = [c.chunk_id for c in result.citations]
            used = False
            if ids:
                with self._engine.connect() as conn:
                    used = (
                        conn.execute(
                            sql_text("SELECT 1 FROM chunks WHERE provisional = 1 AND id IN ("
                                     + ",".join(f":i{n}" for n in range(len(ids))) + ") LIMIT 1"),
                            {f"i{n}": cid for n, cid in enumerate(ids)},
                        ).first()
                        is not None
                    )
            cov = library_coverage(self._engine, used_provisional=used)
        except Exception:  # noqa: BLE001 -- coverage is advisory; never fail an answer
            logger.debug("tier coverage unavailable", exc_info=True)
            return {}
        if cov is None:
            return {}
        out: dict[str, Any] = {}
        if result.index_coverage is None:
            out["index_coverage"] = cov
        if used:
            out["validation_warnings"] = [*result.validation_warnings, coverage_statement(cov)]
        return out

    @staticmethod
    @timed_phase("scope_resolve")
    def _combine_scope(
        named_ids: list[str], boundary: ResolvedScope | None
    ) -> tuple[list[str] | None, bool]:
        """`(effective, outside)`: the version ids searches run inside (None =
        unrestricted), and whether a file the question named lies wholly outside
        the boundary. A named file narrows the boundary (intersection); it never
        widens it."""
        if boundary is None or boundary.version_ids is None:
            return (list(named_ids) if named_ids else None), False
        allowed = set(boundary.version_ids)
        if named_ids:
            inside = [v for v in named_ids if v in allowed]
            return inside, not inside
        return list(boundary.version_ids), False

    @staticmethod
    def _named_source_gap(signals: QuerySignals | None, boundary: ResolvedScope | None) -> bool:
        """M-B2 source completeness. True when the question EXPLICITLY names a file that cannot be part of the
        answer, so answering from the rest would silently present a partial result as complete:

        - a named file that exists only as an ineligible version (revoked/removed source, superseded, pending,
          failed), next to any other named file or alone: its byte-identical twin is never a substitute;
        - a quoted file name that no version of the library carries, next to a file that exists;
        - several named files of which at least one lies outside the caller's selected scope.

        A single named file outside the selected scope keeps its own message (`_outside_message`). A file-name
        mention is an identity hint, never an authorization: nothing here can add a version to the scope. The
        names were classified in `_query_signals`; no name is ever echoed to the caller."""
        if signals is None:
            return False
        if getattr(signals, "named_gap", False):
            return True
        allowed = set(boundary.version_ids) if boundary is not None and boundary.version_ids is not None else None
        for variants in getattr(signals, "named_variants", ()):
            # one name, several different files: unresolvable unless the selected scope leaves exactly one
            live = [v for v in variants if allowed is None or set(v) & allowed]
            if len(live) > 1:
                return True
        groups = getattr(signals, "named_groups", ())
        if allowed is None or len(groups) < 2:
            return False
        return any(not (set(g) & allowed) for g in groups)

    def _document_groups(self, signals: QuerySignals | None, boundary: ResolvedScope | None) -> list[tuple[str, ...]]:
        """Selected-document coverage: with a DOCUMENTS scope of two or more documents, each selected document is a
        required group, driven by the same M-B3/M-B4 machinery as named files. Empty when the question itself names
        files (the named files narrow the selection and keep their own groups) or for any other kind of scope, so a
        question without a document selection behaves exactly as before."""
        if boundary is None or getattr(boundary, "kind", None) != ScopeKind.DOCUMENTS:
            return []
        groups = [tuple(g) for g in getattr(boundary, "groups", ()) if g]
        if len(groups) < 2:
            return []
        if signals is not None and self._settings.query_scope_enabled and signals.scope_version_ids:
            return []
        return groups

    def _required_groups(self, signals: QuerySignals | None, boundary: ResolvedScope | None) -> list[tuple[str, ...]]:
        """M-B4: the versions of each file the question itself names, when it names two or more available files
        (`named_scope`, set only when no named file is unavailable). One tuple per file: a byte-identical twin has a
        different name, so it is never part of another file's group and never a substitute. Intersected with the
        selected boundary; a mention never adds a version, so this can only be a subset of what was already allowed."""
        doc_groups = self._document_groups(signals, boundary)
        if signals is None or not self._settings.query_scope_enabled:
            return doc_groups
        groups = [tuple(g) for g in getattr(signals, "named_scope", ())]
        if len(groups) < 2:
            return doc_groups
        allowed = set(boundary.version_ids) if boundary is not None and boundary.version_ids is not None else None
        if allowed is not None:
            groups = [tuple(v for v in g if v in allowed) for g in groups]
        return [g for g in groups if g]

    def _abstain_coverage(
        self, question: str, mode: QueryMode, boundary: ResolvedScope | None, standalone: str | None,
        signals: QuerySignals | None, message: str, reason: AbstentionReason, warning: str,
    ) -> QueryResult:
        """M-B4: a multi-file answer that cannot cover every named file is refused with a closed code and a constant
        message that names nothing; no partial comparison is ever presented as complete."""
        return QueryResult(
            question=question, answer=message, citations=[], abstained=True, validation_warnings=[warning],
            mode=mode.value, standalone_query=standalone,
            scoped_to=list(signals.scope_files) if signals is not None and signals.scope_files else None,
            scope_label=boundary.label if boundary is not None else None,
            scope_file_count=boundary.file_count if boundary is not None else None,
            abstention_reason=reason.value,
        )

    @staticmethod
    def _represent_groups(groups: list[tuple[str, ...]], evidence: list) -> tuple[frozenset[str], list[int]]:
        """(the best-ranked chunk id of each required file that is present, indices of files with no chunk)."""
        group_of = {v: gi for gi, g in enumerate(groups) for v in g}
        first: dict[int, str] = {}
        for ev in evidence:
            gi = group_of.get(ev.evidence_version_id)
            if gi is not None and gi not in first:
                first[gi] = ev.chunk_id
        return frozenset(first.values()), [gi for gi in range(len(groups)) if gi not in first]

    def _agent_cover_required(
        self, question: str, standalone: str | None, resolved: list, groups: list[tuple[str, ...]]
    ) -> tuple[list | None, bool]:
        """M-B4, agent path. The evidence of an agent run is whatever it chose to read; for a question that names
        several files every one of them must be represented. Files the agent never read get a bounded scoped search
        (inside that file's authorized versions only: the same primitive and filters as the fast path) and are
        added; the caller then re-writes the answer from the complete context. Returns (evidence, supplemented);
        evidence is None when a required file has nothing retrievable."""
        _, missing = self._represent_groups(groups, resolved)
        if not missing:
            return resolved, False
        ids = [e.chunk_id for e in resolved]
        for gi in missing:
            got = [rc.chunk_id for rc in self._hybrid(question, standalone, list(groups[gi]), top_k=2)]
            if not got:
                return None, True
            ids += [c for c in got if c not in ids]
        try:
            merged = self._resolver.resolve_many(ids)
        except ChunkNotFoundError:
            return None, True
        if self._represent_groups(groups, merged)[1]:
            return None, True
        return merged, True

    def _abstain_source_unavailable(
        self, question: str, mode: QueryMode, boundary: ResolvedScope | None, standalone: str | None
    ) -> QueryResult:
        """No search, no model call, a closed abstention code and a message that names nothing."""
        return QueryResult(
            question=question,
            answer=SOURCE_UNAVAILABLE_MESSAGE,
            citations=[],
            abstained=True,
            validation_warnings=["a named file is not available"],
            mode=mode.value,
            standalone_query=standalone,
            scope_label=boundary.label if boundary is not None else None,
            scope_file_count=boundary.file_count if boundary is not None else None,
            abstention_reason=AbstentionReason.SOURCE_UNAVAILABLE.value,
        )

    def _abstain_for_scope(
        self,
        question: str,
        mode: QueryMode,
        boundary: ResolvedScope,
        message: str,
        reason: str,
        *,
        standalone: str | None = None,
        scoped_to: list[str] | None = None,
        warning: str | None = None,
    ) -> QueryResult:
        return QueryResult(
            question=question,
            answer=message,
            citations=[],
            abstained=True,
            validation_warnings=[warning] if warning else [],
            mode=mode.value,
            standalone_query=standalone,
            scoped_to=scoped_to,
            scope_label=boundary.label,
            scope_file_count=boundary.file_count,
            abstention_reason=reason,
        )

    @staticmethod
    def _outside_message(boundary: ResolvedScope) -> str:
        noun = "source" if boundary.kind.value == "source" else "folder"
        return (
            f"The file you named is outside the selected {noun} ({boundary.label}), "
            "so nothing was searched. Choose a wider scope to search it."
        )

    def _ask_fast(
        self,
        question: str,
        history: list[ConversationTurn] | None = None,
        boundary: ResolvedScope | None = None,
        on_delta: Callable[[str], None] | None = None,
        scope_sink: dict[str, Any] | None = None,
    ) -> QueryResult:
        # Follow-up rewrite: never on the first turn. The agent path computes
        # the same rewrite once per run (see `_ask_agent`).
        standalone = self._rewrite_followup(question, history)
        signals = self._query_signals(question, standalone, history)
        named_ids = (
            list(signals.scope_version_ids)
            if signals is not None and self._settings.query_scope_enabled
            else []
        )
        _d = (scope_sink or {}).get("diag")
        if _d is not None and signals is not None:
            _d.bindings(named_files=list(signals.scope_files)[:12], named_version_ids=named_ids[:12],
                        has_period=signals.has_period, standalone_query_used=bool(standalone))
        if self._named_source_gap(signals, boundary):
            return self._abstain_source_unavailable(question, QueryMode.FAST, boundary, standalone)
        scope_ids, outside = self._combine_scope(named_ids, boundary)
        scoped_to = list(signals.scope_files) if named_ids and signals is not None else None
        if scope_sink is not None and not outside:
            scope_sink["ids"] = None if scope_ids is None else list(scope_ids)
        if outside and boundary is not None:
            return self._abstain_for_scope(
                question, QueryMode.FAST, boundary, self._outside_message(boundary),
                AbstentionReason.NO_EVIDENCE.value,
                standalone=standalone, scoped_to=None,  # the canonical name of a file outside the selection is never returned
                warning="the named file is outside the selected scope",
            )
        required = self._required_groups(signals, boundary)
        if len(required) > max(self._top_k, 1):
            # M-B4: more files named than evidence slots; one chunk per file cannot be guaranteed.
            return self._abstain_coverage(
                question, QueryMode.FAST, boundary, standalone, signals, TOO_MANY_SOURCES_MESSAGE,
                AbstentionReason.CONTEXT_BUDGET_EXCEEDED, "more files were named than the answer can cover",
            )
        # Identity-first: only when nothing more explicit (a named file, a multi-file requirement) decides.
        identity = None
        if not named_ids and not required:
            identity = self._identify(
                unified.without_clause_refs(question) if (scope_sink or {}).get("unified_plan") is not None else question,
                standalone, scope_ids, boundary,
            )
        if identity is not None and identity.status != "resolved":
            return self._refuse_identity(question, QueryMode.FAST, boundary, standalone, identity)
        self._note_multi(identity)
        doc_layer = self._get_doc_layer() if identity is None else None
        doc_info: dict[str, Any] = {}
        if identity is not None:
            # Narrow to the named documents: same filters, same grants, smaller set.
            scope_ids = list(identity.version_ids)
            scoped_to = list(identity.file_names)
            if len(identity.groups) >= 2:
                required = list(identity.groups)
            if scope_sink is not None:
                scope_sink["ids"] = list(scope_ids)
            doc_info["identity_first"] = {"status": "resolved", "version_ids": list(scope_ids)}
        route_decision = None
        if doc_layer is not None and not named_ids:
            with phase("doc_route"):
                route_decision = doc_layer.route(question, scope_ids)
            if route_decision is not None:
                doc_info["route"] = {
                    "routed": route_decision.routed, "reason": route_decision.reason,
                    "documents": len(route_decision.version_ids), "top_score": round(route_decision.top_score, 2),
                }
            looked = doc_layer.lookup_answer(question, route_decision, self._resolver)
            if looked is not None:
                answer_obj, ev = looked
                doc_info["lookup"] = answer_obj.field
                _code_built(answer_obj.answer)
                return QueryResult(
                    question=question, answer=answer_obj.answer,
                    citations=[Citation(citation_label=ev.citation_label, chunk_id=ev.chunk_id,
                                        source_display_name=ev.source_display_name)],
                    abstained=False, validation_warnings=[], mode=QueryMode.FAST.value,
                    standalone_query=standalone, scoped_to=scoped_to, doc_layer=doc_info,
                )
        search_scope = scope_ids
        with phase("search"):
            if identity is None:
                ranked_chunks = self._hybrid(question, standalone, scope_ids, **self._diag_kw(scope_sink))
                ranked_chunks = self._ensure_named_coverage(question, standalone, ranked_chunks, signals, boundary)
            else:
                ranked_chunks = self._identity_search(identity, question)
        party_passages: frozenset[str] = frozenset()
        if self._identity_first_on() and not named_ids and ranked_chunks:
            ranked_chunks, party_passages = self._add_identity_passages(question, ranked_chunks, identity, doc_info)
        front_ids: frozenset[str] = frozenset()
        if ranked_chunks and self._settings.explicit_source_resolution:
            ranked_chunks, front_ids = self._add_front_matter(
                question, ranked_chunks, identity, named_ids, scope_ids, boundary, doc_info,
            )
        identity_on = doc_layer is not None and doc_layer.identity_on and not named_ids
        extra_scope = (
            doc_layer.routed_scope(route_decision, scope_ids)
            if doc_layer is not None and not identity_on else None
        )
        if identity_on:
            ranked_chunks = self._identity_leg(doc_layer, question, standalone, scope_ids, ranked_chunks, doc_info)
            if (doc_info.get("identity") or {}).get("reason") == "named_source_unavailable":
                # The question quotes a file that exists only as a revoked/superseded/pending version: say so
                # instead of answering from other documents (M-B1b). Flag-on only; closed abstention code.
                return QueryResult(
                    question=question,
                    answer=SOURCE_UNAVAILABLE_MESSAGE,
                    citations=[], abstained=True,
                    validation_warnings=["the named file is not available"],
                    mode=QueryMode.FAST.value, standalone_query=standalone, scoped_to=scoped_to,
                    abstention_reason=AbstentionReason.SOURCE_UNAVAILABLE.value, doc_layer=doc_info,
                )
        if extra_scope:
            # Additive: the global legs above are untouched; chunks of the one
            # named document are appended as extra candidates (never removed).
            with phase("search"):
                boost = self._hybrid(question, standalone, extra_scope, top_k=doc_layer.extra_k)
            have = {rc.chunk_id for rc in ranked_chunks}
            added = [rc for rc in boost if rc.chunk_id not in have]
            ranked_chunks = list(ranked_chunks) + added
            doc_info["added_chunks"] = len(added)
        kag_plan = None
        if not named_ids and identity is None and ranked_chunks and self._kag_on():
            ranked_chunks, kag_plan = self._kag_scope(question, standalone, scope_ids, ranked_chunks, doc_info)
        if not ranked_chunks and (named_ids or identity is not None):
            # The named file yields nothing retrievable: say so; never widen the
            # search to other files behind the user's back.
            names = ", ".join(scoped_to or [])
            return QueryResult(
                question=question,
                answer=f"Nothing was found in {names}: it has no searchable content, "
                "so no other file was searched.",
                citations=[],
                abstained=True,
                validation_warnings=[f"no retrievable chunks in the named file {names}"],
                mode=QueryMode.FAST.value,
                standalone_query=standalone,
                scoped_to=scoped_to,
            )

        if not ranked_chunks:
            # Nothing retrieved at all -- skip generation entirely. There is
            # no context to ground an answer in, so there's nothing useful
            # for the model to do; calling the gateway here would just risk
            # an ungrounded (potentially hallucinated) answer for no benefit.
            return QueryResult(
                question=question,
                answer=ABSTENTION_PHRASE,
                citations=[],
                abstained=True,
                validation_warnings=[],
                mode=QueryMode.FAST.value,
                standalone_query=standalone,
                scoped_to=scoped_to,
            )

        try:
            with phase("resolve_evidence"):
                resolved = self._resolver.resolve_many([rc.chunk_id for rc in ranked_chunks])
        except ChunkNotFoundError:
            return QueryResult(
                question=question, answer=ABSTENTION_PHRASE, citations=[],
                abstained=True, validation_warnings=["retrieved evidence is no longer available"],
                mode=QueryMode.FAST.value, standalone_query=standalone,
                scoped_to=scoped_to,
            )
        diag = (scope_sink or {}).get("diag")
        if diag is not None:
            fused_ids = {r["chunk_id"] for r in diag._data["retrieval"]["fused"]}
            diag.stage("candidates_resolved", count=len(resolved), identity_first=identity is not None,
                       added_after_fusion=len([r for r in resolved if r.chunk_id not in fused_ids]),
                       path="fast")
        if self._settings.id_followup:
            resolved = self._append_id_followups(question, resolved, search_scope)
        family_note = None
        if doc_layer is not None:
            _before_family = list(resolved)
            resolved, family_note = doc_layer.family_filter(resolved)
            if family_note:
                doc_info["family_note"] = True
            if diag is not None:
                kept = {r.chunk_id for r in resolved}
                diag.rejected("family_filter", "older_version_of_a_document_family",
                              [r for r in _before_family if r.chunk_id not in kept])
        unified_plan = (scope_sink or {}).get("unified_plan")
        unified_protected: frozenset[str] = frozenset()
        if unified_plan is not None:
            try:
                resolved, unified_protected, unified_info = self._unified_cover(
                    unified_plan, question, standalone, resolved, scope_ids,
                    list(identity.file_names) if identity is not None else list(unified_plan.names),
                    scope_sink,
                )
                if doc_info.get("front_matter"):
                    unified_info = {**(unified_info or {}), "front_matter": doc_info["front_matter"]}
                scope_sink["unified_info"] = unified_info
            except Exception:  # coverage is advisory; the ordinary evidence stands
                logger.warning("unified coverage failed; evidence unchanged", exc_info=True)
        # Token-budget fitting is FAST-PATH ONLY: `resolved` is in rank order
        # (best first), so dropping the tail drops the weakest chunks. Agent
        # chunks are in read order, not rank order, so the agent path has no
        # equivalent and relies on the agent's own bounded tool budget.
        protected: frozenset[str] = frozenset()
        if required:
            # M-B4: every file the question names must be in the evidence the model sees.
            protected, missing = self._represent_groups(required, resolved)
            if missing:
                return self._abstain_coverage(
                    question, QueryMode.FAST, boundary, standalone, signals, NO_COVERAGE_MESSAGE,
                    AbstentionReason.NO_EVIDENCE, "a named file has no retrievable evidence for this question",
                )
        protected = protected | unified_protected | front_ids
        # A sentence cut by a chunk boundary is completed from the adjacent chunk (bounded; same chunk ids and labels).
        resolved = bridge_boundaries(self._engine, resolved)
        grounding_on = self._settings.table_row_grounding
        with phase("prompt_assembly"):
            _before_fit = list(resolved)
            system, prompt, resolved, dropped = self._fit_prompt(
                question, history, resolved, protected, row_grounding=grounding_on,
            )
            if diag is not None:
                _gone = set(dropped or ())
                diag.rejected("prompt_fit", "dropped_to_fit_token_budget", [r for r in _before_fit if r.chunk_id in _gone])
                diag.selected("prompt", resolved)
                diag.stage("prompt_fit", offered=len(_before_fit), shown=len(resolved), dropped=len(_gone),
                           protected=len(protected))
            # Read from the passages that survived fitting, so every row shown
            # or cited is one the model was authorised to see.
            named = self._named_rows(question, resolved) if grounding_on else table_rows.NamedRows()
            if required and self._represent_groups(required, resolved)[1]:
                return self._abstain_coverage(
                    question, QueryMode.FAST, boundary, standalone, signals, CONTEXT_TOO_SMALL_MESSAGE,
                    AbstentionReason.CONTEXT_BUDGET_EXCEEDED, "the context window cannot hold every named file",
                )

            # Ambiguous period (doc 05 section 6): no file scope, no stated period,
            # and the chunks that will be shown come from same-sheet workbooks of
            # different fiscal years. The model is told to answer for each and ask.
            ambiguity: PeriodAmbiguity | None = None
            if (
                self._settings.query_ambiguity_enabled
                and signals is not None
                and not named_ids
                and not signals.has_period
            ):
                ambiguity = detect_period_ambiguity(resolved)
                if ambiguity is not None:
                    system += period_ambiguity_note(
                        [(o.file, o.fiscal_year, o.context_lines) for o in ambiguity.options]
                    )

        thinking_record: dict[str, Any] | None = None
        if getattr(self._settings, "adaptive_thinking_enabled", False):
            system += "\n\n" + ADAPTIVE_QUOTE_NOTE
            thinking_record = self._adaptive_thinking(question, history, resolved, scope_sink, boundary)
            if adaptive.quantity_under_condition(question):
                # The steps are written into the answer, where they can be checked, instead of into hidden reasoning that
                # took 40 seconds and still left the condition out.
                system += "\n\n" + CONDITION_QUANTITY_NOTE
                adaptive.THINK_OVERRIDE.set(False)
                thinking_record = {**thinking_record, "think": False, "quantity_under_condition": True}
            if scope_sink is not None:
                scope_sink["thinking"] = thinking_record

        if kag_plan is not None and kag_plan.clause_absent:
            system += kag_graph.absent_note(kag_plan, kag_graph.pick_cite_label(kag_plan, resolved))
        guard_left = (scope_sink or {}).get("coverage_limitations") or []
        if guard_left:
            system += coverage_guard.model_instruction(guard_left)
        try:  # a rule stated for a range ("Grade 5 and above") covers the value the question names inside it
            from docket.intelligence.query import range_clause

            labels = {r.chunk_id: r.citation_label for r in resolved}
            system += range_clause.model_note(question, [(r.chunk_id, r.text) for r in resolved], labels.get)
        except Exception:  # noqa: BLE001
            logger.warning("range clause note unavailable", exc_info=True)

        # Flagged deterministic compute stage: default off, and then nothing
        # below differs from the previous behaviour.
        compute_record: dict[str, Any] | None = None
        if self._settings.compute_stage_enabled:
            system, compute_record = self._compute_stage(
                question, standalone, system, resolved, ambiguity is not None
            )

        if scope_sink is not None:
            scope_sink["retrieved_passages"] = [(r.chunk_id, r.text) for r in resolved]
            scope_sink["retrieved_evidence"] = list(resolved)  # INT-08: the conflict check reads what the model saw
        with phase("generation"):
            if named.damaged:
                answer = _code_built(table_rows.unreadable_answer(named))
            else:
                # A checked answer is not streamed: text that may be replaced
                # because it came from another row is never shown first.
                answer = self._generate_answer(system, prompt, None if named.rows else on_delta)

        result = self._finalize_answer(
            question=question, answer=answer, resolved=resolved,
            mode=QueryMode.FAST, retry_system=system, retry_prompt=prompt,
            dropped_chunk_ids=dropped, required=required,
            allow_citation_retry=not named.damaged,
        )
        if named.rows and not named.damaged:
            result = self._row_check(
                result, question=question, resolved=resolved, named=named,
                system=system, prompt=prompt, dropped_chunk_ids=dropped,
            )
        if not named.damaged:
            result = self._cite_parties(result, resolved, party_passages)
        if family_note and not result.abstained:
            result = result.model_copy(update={"answer": f"{result.answer}\n\n{family_note}"})
        if guard_left and not result.abstained:
            # Deterministic, code-built: says only what was not retrieved, never what the document contains.
            result = result.model_copy(update={"answer": f"{result.answer}\n\n{coverage_guard.limitation_note(guard_left)}"})
        if thinking_record is not None and not result.abstained and result.citations:
            cited = {c.chunk_id for c in result.citations}
            note = adaptive.quote_warning(result.answer, [r.text for r in resolved if r.chunk_id in cited])
            if note:
                result = result.model_copy(update={"validation_warnings": [*result.validation_warnings, note]})
        return result.model_copy(update={
            "doc_layer": {**(result.doc_layer or {}), **(doc_info or {})} or None,
            "standalone_query": standalone,
            "scoped_to": scoped_to,
            "ambiguity": ambiguity.to_dict() if ambiguity is not None else None,
            "compute": compute_record,
        })

    def _adaptive_thinking(
        self, question: str, history: list[ConversationTurn] | None, resolved: list[ResolvedEvidence],
        scope_sink: dict[str, Any] | None, boundary: ResolvedScope | None = None,
    ) -> dict[str, Any]:
        """Decide (before generation) whether this answer runs with thinking off, and arm the override for it."""
        plan = (scope_sink or {}).get("unified_plan")
        if plan is None:
            decision = adaptive.Decision(False, ["no_plan"])
        else:
            groups = plan.documents or self._selected_single_document(question, plan, boundary)
            versions = set(groups[0]) if len(groups) == 1 else set()
            n_passages = sum(1 for r in resolved if r.evidence_version_id in versions)
            decision = adaptive.thinking_decision(
                question, route=plan.route, n_documents=len(groups), n_passages=n_passages,
                has_history=bool(history),
            )
        adaptive.THINK_OVERRIDE.set(False if decision.eligible else None)
        think = False if decision.eligible else bool(self._settings.answer_think)
        return {"eligible": decision.eligible, "reasons": list(decision.reasons), "think": think}

    def _selected_single_document(
        self, question: str, plan: unified.RoutePlan, boundary: ResolvedScope | None
    ) -> tuple[tuple[str, ...], ...]:
        """The one document a hand-selected scope names, when the question text resolved none and names no other
        document: the versions of that document, else (). A question that names a file outside the selection, an
        identity refusal, or a selection of two or more documents never counts."""
        if boundary is None or getattr(boundary, "kind", None) != ScopeKind.DOCUMENTS or boundary.empty:
            return ()
        selected = [tuple(g) for g in getattr(boundary, "groups", ()) if g]
        if len(selected) != 1 or "refused" in plan.reason or "outside scope" in plan.reason:
            return ()
        try:
            signals = self._query_signals(question, None, None)
        except Exception:
            return ()
        if signals is not None and set(signals.scope_version_ids or ()) - set(selected[0]):
            return ()
        # Adaptive eligibility may inspect only the selected versions. Named-file availability
        # is already checked by routing; it never authorizes a library-wide content scan.
        try:
            found = identity_first.resolve_in_library(
                self._engine, unified.without_clause_refs(question), list(selected[0]),
                file_names=bool(self._settings.explicit_source_resolution),
            )
        except Exception:  # noqa: BLE001
            return ()
        if found.status != "none" and not (found.status == "resolved" and set(found.version_ids) <= set(selected[0])):
            return ()
        return (selected[0],)

    # -- identity-first retrieval (doc_identity_routing = "first", default off) ----

    def _identity_first_on(self) -> bool:
        # The unified engine turns identity-first retrieval on for one question at a time (never the setting).
        return unified.FORCE_IDENTITY.get() or str(getattr(self._settings, "doc_identity_routing", "off")).lower() == "first"

    def _identify(
        self, question: str, standalone: str | None, scope_ids: list[str] | None, boundary: ResolvedScope | None,
    ) -> identity_first.Resolution | None:
        """The documents the question names, or a refusal. None when the flag is off, no document is clearly named,
        or anything fails: the caller then searches exactly as without it. Only the versions in `scope_ids` (else
        every eligible one) are candidates, so a result can narrow the scope and never widen it."""
        if not self._identity_first_on():
            return None
        try:
            with phase("doc_identity"):
                by_file = bool(self._settings.explicit_source_resolution)
                found = identity_first.resolve_in_library(self._engine, question, scope_ids, file_names=by_file)
                if found.status == "none" and standalone:
                    found = identity_first.resolve_in_library(self._engine, standalone, scope_ids, file_names=by_file)
        except Exception:  # noqa: BLE001
            logger.warning("document identity resolution failed; searching as usual", exc_info=True)
            return None
        if scope_ids is not None and not set(found.version_ids) <= set(scope_ids):
            logger.warning("document identity resolution left the scope; ignored")
            return None
        if found.status == "unknown" and boundary is not None and boundary.kind == ScopeKind.DOCUMENTS:
            # The user picked the documents by hand: that selection says which documents the question is about.
            return None
        return None if found.status == "none" else found

    def _refuse_identity(
        self, question: str, mode: QueryMode, boundary: ResolvedScope | None, standalone: str | None,
        found: identity_first.Resolution,
    ) -> QueryResult:
        """No search, no model call, a closed abstention code and a message that names nothing."""
        ambiguous = found.status == "ambiguous"
        return QueryResult(
            question=question,
            answer=AMBIGUOUS_DOCUMENT_MESSAGE if ambiguous else UNKNOWN_DOCUMENT_MESSAGE,
            citations=[],
            abstained=True,
            validation_warnings=[found.reason],
            mode=mode.value,
            standalone_query=standalone,
            scope_label=boundary.label if boundary is not None else None,
            scope_file_count=boundary.file_count if boundary is not None else None,
            abstention_reason=(
                AbstentionReason.NO_EVIDENCE if ambiguous else AbstentionReason.SOURCE_UNAVAILABLE
            ).value,
            doc_layer={"identity_first": {"status": found.status}},
        )

    def _note_multi(self, identity: identity_first.Resolution | None) -> None:
        """Remember, for this question only, that it asks for several documents (and which one was identified when
        the others were not), so the answer is told not to claim absence and says what could not be identified."""
        multi = bool(self._settings.explicit_source_resolution and identity is not None and len(identity.groups) >= 2)
        self._multi_question = multi
        self._partial_name = identity.file_names[0] if multi and identity.partial else None

    def _identity_search(self, identity: identity_first.Resolution, question: str = "") -> list:
        """Search inside the named documents for the question without their names. With several documents each
        gets its own search, interleaved by rank, so one document cannot crowd out another."""
        if len(identity.groups) == 1:
            return self._hybrid(identity.query, None, list(identity.groups[0]))
        limit = max(self._top_k, 1)
        per_document = [self._hybrid(identity.query, None, list(g), top_k=limit) for g in identity.groups]
        # Each ask of a multi-part question is also searched on its own inside the document it names (an ask that
        # names none is searched in every document), and that ask's best passages are guaranteed a slot: the
        # whole-question ranking is blurred across the asks and can leave one ask's passage below filler.
        asks = ask_clauses(question or identity.query)
        reserved: list = []
        if asks:
            markers = [
                document_markers(
                    name, [b.get("reference", "") for b in identity.basis if str(b.get("document", "")).lower() == name.lower()]
                ) if name != identity_first.OTHER_DOCUMENTS else set()
                for name in identity.file_names
            ]
            if len(markers) == len(identity.groups):
                for group, own in zip(identity.groups, clauses_for_documents(asks, markers)):
                    for ask in own:
                        for rc in self._hybrid(ask, None, list(group), top_k=ASK_RESERVE):
                            if all(rc.chunk_id != r.chunk_id for r in reserved):
                                reserved.append(rc)
        reserved = reserved[: max(limit // 2, 1)]
        chosen = identity_first.allocate_evidence(per_document, limit - len(reserved))
        have = {rc.chunk_id for rc in reserved}
        return [*reserved, *(rc for rc in chosen if rc.chunk_id not in have)][:limit]

    def _identity_passage_ids(self, versions: list[str]) -> dict[str, str]:
        """version id -> party passage chunk id; empty on any failure. `versions` must already be inside the
        search scope."""
        try:
            return identity_first.identity_passages(self._engine, versions)
        except Exception:  # noqa: BLE001
            logger.warning("identity passages unavailable; evidence unchanged", exc_info=True)
            return {}

    def _identity_evidence(self, versions: list[str]) -> list[ResolvedEvidence]:
        """Citable party passages of `versions` (already inside the search scope); empty on any failure."""
        passages = self._identity_passage_ids(versions)
        try:
            return self._resolver.resolve_many([passages[v] for v in versions if v in passages])
        except Exception:  # noqa: BLE001
            logger.warning("identity passages unavailable; evidence unchanged", exc_info=True)
            return []

    def _agent_identity_evidence(
        self, question: str, history: list[ConversationTurn] | None, identity: identity_first.Resolution | None,
        messages: list, answer: str, resolved: list[ResolvedEvidence], required: list[tuple[str, ...]],
    ) -> tuple[str, list[ResolvedEvidence], frozenset[str], tuple[str, str] | None]:
        """Identity-first, agent path: the party passages of the documents in play (the named ones, else for a
        question asking who the parties are, those the agent read). The agent's own run is untouched. When the
        answer needs one the agent never read -- the question asks for parties, or the answer states a party the
        read passages do not show -- the answer is written again from the read evidence plus those passages, so a
        passage is only ever citable after the model has seen it. A calculated answer is never rewritten.
        Returns `(answer, evidence, party passage ids, (system, prompt) if rewritten)`."""
        asks = identity_first.asks_parties(question)
        if identity is None and not asks:
            return answer, resolved, frozenset(), None
        versions = (
            list(identity.version_ids) if identity is not None
            else list(dict.fromkeys(e.evidence_version_id for e in resolved))
        )
        found = self._identity_evidence(versions)
        ids = frozenset(e.chunk_id for e in found)
        have = {e.chunk_id for e in resolved}
        unread = [e for e in found if e.chunk_id not in have]
        if not unread or _used_calculation(messages):
            return answer, resolved, ids, None
        if not asks:
            _, missing_support = identity_first.cite_party_names(
                answer, [e.text for e in resolved], [(e.citation_label, e.text) for e in unread]
            )
            if not missing_support:
                return answer, resolved, ids, None
        protected = self._represent_groups(required, resolved)[0] if required else frozenset()
        system, prompt, fitted, _dropped = self._fit_prompt(question, history, list(resolved) + unread, protected)
        if required and self._represent_groups(required, fitted)[1]:
            return answer, resolved, ids, None
        with phase("generation"):
            rewritten = self._generate_answer(system, prompt, None)
        return rewritten, fitted, ids, (system, prompt)

    def _cite_parties(
        self, result: QueryResult, resolved: list[ResolvedEvidence], party_passages: frozenset[str],
    ) -> QueryResult:
        """Identity-first only: a party name an answer states must be shown by a cited passage. Where none shows
        it and a party passage the model was given, from a document the answer already cites, introduces that
        name, add that passage's citation. Never applied to an abstention or an answer carrying warnings; any
        failure leaves the validated answer unchanged."""
        if not party_passages or result.abstained or result.validation_warnings or not result.citations:
            return result
        try:
            cited_ids = {c.chunk_id for c in result.citations}
            cited = [e for e in resolved if e.chunk_id in cited_ids]
            documents = {e.evidence_version_id for e in cited}
            offered = [
                e for e in resolved
                if e.chunk_id in party_passages and e.chunk_id not in cited_ids and e.evidence_version_id in documents
            ]
            if not offered:
                return result
            answer, added = identity_first.cite_party_names(
                result.answer, [e.text for e in cited], [(e.citation_label, e.text) for e in offered]
            )
            if not added:
                return result
            # Revalidated like any citation: the passages must still resolve now.
            self._resolver.resolve_many([e.chunk_id for e in offered if e.citation_label in added])
            citations = [
                Citation(citation_label=e.citation_label, chunk_id=e.chunk_id,
                         source_display_name=e.source_display_name)
                for e in resolved if e.chunk_id in cited_ids or e.citation_label in added
            ]
            return result.model_copy(update={"answer": answer, "citations": unique_citations(citations)})
        except Exception:  # noqa: BLE001
            logger.warning("party citations unavailable; answer unchanged", exc_info=True)
            return result

    def _add_identity_passages(
        self, question: str, ranked: list, identity: identity_first.Resolution | None, doc_info: dict[str, Any],
    ) -> tuple[list, frozenset[str]]:
        """Add the passage saying who a document is between. Returns `(ranked, ids of the party passages)`.

        Named documents: always, directly after the best passage of each, so budget fitting keeps it. A question
        that names none but asks who the parties are: one for each retrieved document, after every retrieved
        passage in rank order, so budget fitting drops these first and never a retrieved one. Only versions already
        inside the search scope are read. Any failure leaves `ranked` unchanged."""
        from docket.knowledge.retrieval.hybrid import RankedChunk

        try:
            if identity is not None:
                # with an unidentified document the group of all others is not one document: only the named one
                versions = list(identity.groups[0]) if identity.partial else list(identity.version_ids)
            elif identity_first.asks_parties(question):
                of = identity_first.versions_of(self._engine, [rc.chunk_id for rc in ranked])
                versions = list(dict.fromkeys(of[rc.chunk_id] for rc in ranked if rc.chunk_id in of))
            else:
                return ranked, frozenset()
        except Exception:  # noqa: BLE001
            logger.warning("identity passages unavailable; evidence unchanged", exc_info=True)
            return ranked, frozenset()
        passages = self._identity_passage_ids(versions)
        ids = frozenset(passages.values())
        have = {rc.chunk_id for rc in ranked}
        extra = [
            RankedChunk(chunk_id=passages[v], score=0.0)
            for v in versions if v in passages and passages[v] not in have
        ]
        if not extra:
            return ranked, ids
        doc_info.setdefault("identity_first", {"status": "none"})["identity_passages"] = len(extra)
        head = len(identity.groups) if identity is not None else len(ranked)
        return list(ranked[:head]) + extra + list(ranked[head:]), ids

    def _add_front_matter(
        self, question: str, ranked: list, identity: identity_first.Resolution | None, named_ids: list[str],
        scope_ids: list[str] | None, boundary: ResolvedScope | None, doc_info: dict[str, Any],
    ) -> tuple[list, frozenset[str]]:
        """A question asking for the title, author or date of a document gets the document's own front-matter
        chunks (flag `explicit_source_resolution`): running headers repeated on every page otherwise outrank the
        title page. Only documents the question names (or the user selected) and that are inside the search scope;
        the chunks sit right after each document's best passage and count toward the evidence budget (the list is
        cut back to the larger of its original length and `top_k`, from the tail). Any failure leaves `ranked` unchanged."""
        from docket.knowledge.retrieval.hybrid import RankedChunk

        try:
            if not reference_resolution.asks_document_metadata(question):
                return ranked, frozenset()
            if identity is not None:
                versions = list(identity.groups[0]) if identity.partial else list(identity.version_ids)
            elif named_ids:
                versions = list(named_ids)
            elif boundary is not None and boundary.kind == ScopeKind.DOCUMENTS and 0 < len(boundary.groups) <= 3:
                versions = [g[0] for g in boundary.groups]
            else:
                return ranked, frozenset()
            if scope_ids is not None:
                versions = [v for v in versions if v in set(scope_ids)]
            if not versions:
                return ranked, frozenset()
            front = identity_first.front_chunk_ids(self._engine, versions, 2)
            of = identity_first.versions_of(self._engine, [rc.chunk_id for rc in ranked])
            have = {rc.chunk_id for rc in ranked}
            first = {}
            for rc in ranked:
                first.setdefault(of.get(rc.chunk_id), rc.chunk_id)
            new: list = []
            added: list[str] = []
            for rc in ranked:
                new.append(rc)
                version = of.get(rc.chunk_id)
                if version in front and first.get(version) == rc.chunk_id:
                    for chunk_id in front[version]:
                        if chunk_id not in have:
                            have.add(chunk_id)
                            added.append(chunk_id)
                            new.append(RankedChunk(chunk_id=chunk_id, score=0.0))
            # versions with no retrieved chunk at all: their front matter goes after the retrieved ones
            for version in versions:
                for chunk_id in front.get(version, []):
                    if chunk_id not in have:
                        have.add(chunk_id)
                        added.append(chunk_id)
                        new.append(RankedChunk(chunk_id=chunk_id, score=0.0))
            if not added:
                ids = [c for v in versions for c in front.get(v, [])]
                return ranked, frozenset(ids)
            keep = {c for v in versions for c in front.get(v, [])}
            # same budget as before: drop the weakest retrieved passages that are not front matter
            overflow = len(new) - max(len(ranked), self._top_k)
            if overflow > 0:
                for index in range(len(new) - 1, -1, -1):
                    if overflow == 0:
                        break
                    if new[index].chunk_id not in keep:
                        del new[index]
                        overflow -= 1
            doc_info["front_matter"] = {"documents": len(front), "chunks_added": len(added), "chunks": sorted(keep)}
            return new, frozenset(keep)
        except Exception:  # noqa: BLE001
            logger.warning("front matter unavailable; evidence unchanged", exc_info=True)
            return ranked, frozenset()

    def _kag_on(self) -> bool:
        return str(getattr(self._settings, "kag_scoping", "off")).lower() in ("on", "1", "true", "yes")

    def _kag_scope(self, question, standalone, scope_ids, ranked_chunks, doc_info):
        """KAG-lite soft scoping. Returns (ranked_chunks, plan); on any doubt the
        pool is returned unchanged. Scoped candidates are fused with, never
        substituted for, the global pool."""
        from docket.knowledge.retrieval.hybrid import RankedChunk

        try:
            if routing.is_list_question(question):
                doc_info["kag"] = {"mode": "none", "reason": "list question"}
                return ranked_chunks, None
            with phase("kag_plan"):
                plan = kag_graph.plan(self._engine, question, scope_ids)
            doc_info["kag"] = plan.to_dict()
            if not plan.active:
                return ranked_chunks, plan
            with phase("search"):
                scoped = self._hybrid(
                    kag_graph.scoped_query(question, plan), standalone, plan.version_ids, top_k=30
                )
            ids = kag_graph.dedupe_ids(self._engine, [rc.chunk_id for rc in scoped])
            if plan.clause_chunk_ids:
                ids = sorted(ids, key=lambda c: (c not in plan.clause_chunk_ids, ids.index(c)))
            ids = ids[:6]
            if not ids:
                return ranked_chunks, plan
            have = {rc.chunk_id: rc for rc in list(ranked_chunks) + list(scoped)}
            limit = max(len(ranked_chunks), self._top_k)
            glob_ids = [rc.chunk_id for rc in ranked_chunks]
            fused_all = kag_graph.fuse(glob_ids, ids, limit * 3)
            keep = set(kag_graph.dedupe_ids(self._engine, [c for c, _ in fused_all]))
            fused = [(c, sc) for c, sc in fused_all if c in keep][:limit]
            doc_info["kag"]["scoped_chunks"] = len(ids)
            doc_info["kag"]["new_from_scope"] = len({c for c, _ in fused} - set(glob_ids))
            return [RankedChunk(chunk_id=c, score=sc, provisional=have[c].provisional) for c, sc in fused], plan
        except Exception:  # noqa: BLE001
            logger.warning("kag scoping failed; using the global pool", exc_info=True)
            return ranked_chunks, None

    def _identity_leg(self, doc_layer, question, standalone, scope_ids, ranked_chunks, doc_info):
        """M-B1 additive leg. The global pool is never reordered or shrunk except by the weighted fusion of at
        most SCOPED_TOP_K scoped chunks; any doubt (no decision, error) returns `ranked_chunks` unchanged."""
        from docket.knowledge.retrieval.hybrid import RankedChunk
        from docket.knowledge.documents import identity as ident

        try:
            with phase("doc_identity"):
                dec = doc_layer.identity_route(question, scope_ids)
            trace = dec.trace()
            doc_info["identity"] = trace
            if not dec.routed:
                return ranked_chunks
            allowed = list(dec.version_ids)
            if scope_ids is not None:
                allowed = [v for v in allowed if v in set(scope_ids)]        # explicit scope: intersect, never widen
            if not allowed:
                return ranked_chunks
            with phase("search"):
                scoped = self._hybrid(question, standalone, allowed, top_k=30)
            ids = ident.dedupe_preferring(self._engine, [rc.chunk_id for rc in scoped], allowed)[: ident.SCOPED_TOP_K]
            if not ids:
                return ranked_chunks
            have = {rc.chunk_id: rc for rc in list(ranked_chunks) + list(scoped)}
            limit = max(len(ranked_chunks), self._top_k)
            glob_ids = [rc.chunk_id for rc in ranked_chunks]
            fused_all = ident.rrf_fuse(glob_ids, ids, limit * 3)
            keep = set(ident.dedupe_preferring(self._engine, [c for c, _ in fused_all], allowed, only_preferred=True))
            fused = [(c, sc) for c, sc in fused_all if c in keep][:limit]
            trace["scoped_chunks"] = len(ids)
            trace["fused_new"] = len({c for c, _ in fused} - set(glob_ids))
            return [RankedChunk(chunk_id=c, score=sc, provisional=have[c].provisional) for c, sc in fused]
        except Exception:  # noqa: BLE001
            logger.warning("identity routing leg failed; using the global pool", exc_info=True)
            doc_info["identity"] = {"mode": "none", "reason": "error"}
            return ranked_chunks

    def _get_doc_layer(self):
        """The document layer, or None when every flag is off (the default)."""
        layer = getattr(self, "_doc_layer", None)
        if layer is None:
            from docket.knowledge.documents.layer import DocumentLayer

            layer = DocumentLayer(self._engine, get_session_factory(self._engine), self._settings)
            self._doc_layer = layer
        return layer if (layer.routing_on or layer.lookup_on or layer.family_on or layer.identity_on) else None

    def _hybrid(self, question: str, standalone: str | None, scope_ids: list[str] | None, top_k: int | None = None,
                diag: Any = None, stage: str = "search"):
        ranked = self._hybrid_ranked(question, standalone, scope_ids, top_k, diag, stage)
        if diag is not None:
            diag.retrieval_fused(stage, ranked, self._diag_describe, top_k or self._top_k, self._settings.retrieval_pool_k)
        if self._settings.explicit_source_resolution:
            self.last_table_identity = {}
            ranked = resolve_explicit_tables(
                self._engine, ranked, question, top_k or self._top_k, scope_ids, self.last_table_identity
            )
        if self._settings.pdf_table_caption_context:
            ranked = expand_table_captions(self._engine, ranked, question, top_k or self._top_k, scope_ids)
        if self._settings.table_heading_body_expansion:
            self.last_heading_bodies = {}
            ranked = expand_heading_bodies(
                self._engine, ranked, top_k or self._top_k, scope_ids, self.last_heading_bodies
            )
        return ranked

    def _hybrid_ranked(self, question: str, standalone: str | None, scope_ids: list[str] | None, top_k: int | None = None,
                       diag: Any = None, stage: str = "search"):
        return hybrid_search(
            **({"trace": diag, "trace_stage": stage} if diag is not None else {}),
            engine=self._engine,
            table=self._table,
            gateway=self._gateway,
            query=question,
            top_k=top_k or self._top_k,
            page_table=self._page_table,
            manifest_guard=self._manifest_guard,
            **({"extra_queries": [standalone]} if standalone else {}),
            **({"scope_version_ids": scope_ids} if scope_ids is not None else {}),
            **(
                {"pool_k": self._settings.retrieval_pool_k}
                if self._settings.retrieval_pool_k is not None
                else {}
            ),
        )

    def _get_workbook_reader(self) -> WorkbookReader:
        if self._workbook_reader is None:
            self._workbook_reader = WorkbookReader(
                session_factory=get_session_factory(self._engine),
                store=ContentAddressedStore(self._settings.evidence_store_path),
            )
        return self._workbook_reader

    @timed_phase("compute")
    def _compute_stage(
        self,
        question: str,
        standalone: str | None,
        system: str,
        resolved: list[ResolvedEvidence],
        ambiguous: bool,
    ) -> tuple[str, dict[str, Any] | None]:
        """Returns `(system, record)`: `system` with the pinned computed note
        appended when the plan ran, else unchanged; `record` is None when the
        stage did not apply (no arithmetic wording, no spreadsheet chunks)."""
        sheet_chunks = [c for c in resolved if c.sheet]
        if not sheet_chunks or not looks_computational(question, standalone):
            return system, None
        if ambiguous:
            return system, record_for(
                status="fallback",
                fallback_reason="ambiguous period: the answer is per fiscal year, not one computed value",
            )
        raw = ""
        try:
            raw = self._plan_call(question, sheet_chunks)
            steps = parse_plan(
                raw, {c.chunk_id for c in sheet_chunks}, self._settings.compute_max_steps
            )
        except ComputeFallback as exc:
            return system, record_for(status="fallback", raw_plan=raw, fallback_reason=str(exc))
        except GenerationRefusedError:
            raise
        except Exception as exc:  # noqa: BLE001 -- a failed plan must never fail the query
            logger.warning("compute plan call failed (%s); using the normal path", exc)
            return system, record_for(
                status="fallback", raw_plan=raw,
                fallback_reason=f"plan call failed: {type(exc).__name__}: {exc}",
            )
        plan = plan_to_dicts(steps)
        try:
            outcome = execute_plan(
                self._get_workbook_reader(), steps, {c.citation_label for c in resolved}
            )
        except ComputeFallback as exc:
            return system, record_for(status="fallback", plan=plan, fallback_reason=str(exc))
        except Exception as exc:  # noqa: BLE001
            return system, record_for(
                status="fallback", plan=plan,
                fallback_reason=f"execution failed: {type(exc).__name__}: {exc}",
            )
        derivation = derivation_for_record(outcome)
        return system + compute_note(derivation), record_for(
            status="used", plan=plan, derivation=derivation
        )

    def _plan_call(self, question: str, sheet_chunks: list[ResolvedEvidence]) -> str:
        """The one short, deterministic planning call (same style as the
        follow-up rewrite: thinking off, temperature 0, bounded output)."""
        opts: dict[str, Any] = {
            "options": {**sampling(self._settings, temperature=0.0), "num_predict": self._settings.compute_num_predict},
            "think": False,
            "format": "json",
        }
        if self._settings.compute_model:
            opts["model"] = self._settings.compute_model
        system = COMPUTE_PLAN_SYSTEM_PROMPT.replace(
            "{max_steps}", str(self._settings.compute_max_steps)
        )
        prompt = compute_plan_prompt(
            question,
            [(c.chunk_id, c.location or "", c.text) for c in sheet_chunks],
        )
        return self._gateway.generate(system=system, prompt=prompt, **opts) or ""

    def _rewrite_followup(
        self, question: str, history: list[ConversationTurn] | None
    ) -> str | None:
        """One local-model call turning `question` into a standalone search
        query from the preceding turns, or None when there is no history, the
        rewrite is disabled, or the result is unusable (error, empty, the
        abstention phrase, multi-line, over `_MAX_REWRITE_CHARS`, or identical
        to the question). Never raises: any failure means the original
        question alone is searched."""
        if not history or not self._settings.rewrite_enabled:
            return None
        return self._rewrite_with_history(question, history)

    @timed_phase("rewrite")
    def _rewrite_with_history(
        self, question: str, history: list[ConversationTurn]
    ) -> str | None:
        # Citation tags would pollute the query; the prior answer text stays.
        clean = [
            ConversationTurn(
                question=_TAG_WITH_LEAD_RE.sub("", turn.question).strip(),
                answer=_TAG_WITH_LEAD_RE.sub("", turn.answer).strip(),
            )
            for turn in history
        ]
        opts: dict[str, Any] = {
            "options": {
                **sampling(self._settings, temperature=self._settings.rewrite_temperature),
                "num_predict": self._settings.rewrite_num_predict,
            },
            "think": self._settings.rewrite_think,
        }
        if self._settings.rewrite_model:
            opts["model"] = self._settings.rewrite_model
        try:
            raw = self._gateway.generate(
                system=REWRITE_SYSTEM_PROMPT,
                prompt=rewrite_prompt(format_history_block(clean), question),
                **opts,
            )
        except Exception as exc:  # noqa: BLE001 -- a rewrite must never fail the query
            logger.warning("follow-up rewrite failed (%s); using the original question", exc)
            return None
        candidate = (raw or "").strip()
        if not candidate:
            logger.debug("follow-up rewrite was empty; using the original question")
            return None
        if "\n" in candidate or "\r" in candidate:
            logger.debug("follow-up rewrite was multi-line; using the original question")
            return None
        if len(candidate) > _MAX_REWRITE_CHARS:
            logger.debug("follow-up rewrite too long (%d chars); using the original", len(candidate))
            return None
        if ABSTENTION_PHRASE.lower() in candidate.lower():
            logger.debug("follow-up rewrite was the abstention phrase; using the original")
            return None
        if candidate == question.strip():
            return None
        return candidate

    def _generate_answer(
        self, system: str, prompt: str, on_delta: Callable[[str], None] | None
    ) -> str:
        """First answer generation. Streams to `on_delta` when asked to and the
        gateway supports it; otherwise identical to a plain `generate`. A stream
        that fails before its first piece falls back to a plain call; one that
        fails after text was shown re-raises (the caller discards the partial)."""
        if on_delta is None or not isinstance(self._gateway, StreamingInferenceGateway):
            return self._gateway.generate(system=system, prompt=prompt, **self._answer_opts())
        pieces: list[str] = []
        try:
            for piece in self._gateway.generate_stream(
                system=system, prompt=prompt, **self._answer_opts()
            ):
                if not piece:
                    continue
                pieces.append(piece)
                try:
                    on_delta(piece)
                except Exception:  # noqa: BLE001 - display callbacks never alter the answer
                    pass
        except GenerationRefusedError:
            raise
        except InferenceError:
            if pieces:
                raise
            logger.warning("answer stream failed before any text; retrying without streaming")
            return self._gateway.generate(system=system, prompt=prompt, **self._answer_opts())
        return strip_think_block("".join(pieces))

    def _answer_opts(self) -> dict[str, Any]:
        """Sampling for the answering path (fast path and citation repair)."""
        return {
            "options": sampling(self._settings),
            "think": (
                override if (override := adaptive.THINK_OVERRIDE.get()) is not None
                else self._settings.answer_think
            ),
        }

    def _append_id_followups(
        self, question: str, resolved: list[ResolvedEvidence], scope_ids: list[str] | None
    ) -> list[ResolvedEvidence]:
        """Append (after the originals) chunks found by exact-phrase lookup of
        identifiers lacking their own retrieved chunk. Never raises."""
        try:
            extra_ids = followup_chunk_ids(
                self._engine, question, [(r.chunk_id, r.text) for r in resolved],
                per_id=self._settings.id_followup_per_id,
                max_total=self._settings.id_followup_max,
                scope_version_ids=scope_ids,
            )
            if not extra_ids:
                return resolved
            with phase("id_followup"):
                extras = self._resolver.resolve_many(extra_ids)
            logger.info("id follow-up added %d chunk(s)", len(extras))
            return list(resolved) + list(extras)
        except Exception:  # noqa: BLE001 - best-effort enrichment only
            logger.warning("id follow-up failed; continuing without it", exc_info=True)
            return resolved

    def _fit_prompt(
        self,
        question: str,
        history: list[ConversationTurn] | None,
        resolved: list[ResolvedEvidence],
        protected: frozenset[str] = frozenset(),
        row_grounding: bool = False,
    ) -> tuple[str, str, list[ResolvedEvidence], list[str]]:
        """Build the fast-path prompt, dropping the lowest-ranked chunks (the
        tail of `resolved`, which is best-first) until system + history +
        context + question fit in `num_ctx - answer_token_reserve`. Never
        drops below one chunk. Returns `(system, prompt, included, dropped_ids)`.

        Tokens are counted with the embedding tokenizer, which only
        approximates the generator's, so the reserve doubles as the safety
        margin for that mismatch as well as room for the answer."""
        conflict_note = bool(getattr(self._settings, "answer_source_conflict_note", False))
        marks_note = bool(getattr(self._settings, "pdf_format_marks", False))
        if history:
            head = f"Conversation so far:\n{format_history_block(history)}\n\n"
            system = SYSTEM_PROMPT_WITH_HISTORY
        else:
            head = ""
            system = SYSTEM_PROMPT
        typed = bool(getattr(self._settings, "typed_context_channels", False))  # SEC-1: fenced, typed context (default off)
        if typed:
            system += hardening.CHANNEL_NOTE

        def rows_note(chunks: list[ResolvedEvidence]) -> str:
            # "" unless the question names a table row: the prompt is then unchanged.
            return table_rows.note(self._named_rows(question, chunks)) if row_grounding else ""

        def build(chunks: list[ResolvedEvidence]) -> str:
            return (
                f"{head}Context:\n{build_context_block(chunks, typed=typed)}\n\n{rows_note(chunks)}"
                f"{MULTI_DOCUMENT_NOTE if self._multi_question else ''}"
                f"{SOURCE_CONFLICT_NOTE if conflict_note and len({c.evidence_version_id for c in chunks}) > 1 else ''}"
                f"{CROSSED_OUT_NOTE if marks_note and any(MARK_NOTE in c.text for c in chunks) else ''}"
                f"Question: {question}\n\nAnswer:"
            )

        budget = self._settings.num_ctx - self._settings.answer_token_reserve
        counter = get_token_counter()
        # Count the fixed part once and each chunk block once; the joins add a
        # token or two per block, covered by the reserve.
        total = counter.count(system) + counter.count(build([]))
        # The note only shrinks as passages are dropped, so counting it for all
        # of them keeps the fitted prompt within budget.
        total += counter.count(rows_note(resolved))
        costs = [counter.count(build_context_block([chunk])) + 1 for chunk in resolved]
        total += sum(costs)
        initial_total = total
        included = list(resolved)
        if protected:
            # M-B4: the lowest-ranked chunk that is not protected goes first; a protected chunk (the one that
            # represents a named file) is never dropped. The caller checks that the result still covers every file.
            keep = list(zip(resolved, costs))
            while total > budget:
                idx = next((i for i in range(len(keep) - 1, -1, -1) if keep[i][0].chunk_id not in protected), None)
                if idx is None:
                    if len(keep) <= 1:
                        break
                    idx = len(keep) - 1       # even the protected chunks do not fit: the budget wins, the caller abstains
                total -= keep.pop(idx)[1]
            included = [c for c, _ in keep]
            kept_ids = {c.chunk_id for c in included}
            dropped = [chunk.chunk_id for chunk in resolved if chunk.chunk_id not in kept_ids]
        else:
            while total > budget and len(included) > 1:
                included.pop()
                total -= costs[len(included)]
            dropped = [chunk.chunk_id for chunk in resolved[len(included):]]
        if dropped:
            logger.warning(
                "prompt over token budget (%d > %d); dropped %d lowest-ranked chunk(s): %s",
                initial_total, budget, len(dropped), ", ".join(dropped),
            )
        return system, build(included), included, dropped

    def _named_rows(self, question: str, chunks: list[ResolvedEvidence]) -> table_rows.NamedRows:
        if self._settings.table_row_years_need_table:
            return table_rows.named_rows(question, chunks, years_need_table=True)
        return table_rows.named_rows(question, chunks)

    @timed_phase("citation_validation")
    def _finalize_answer(
        self, *, question: str, answer: str, resolved: list[ResolvedEvidence],
        mode: QueryMode, retry_system: str, retry_prompt: str,
        dropped_chunk_ids: list[str] | None = None,
        required: list[tuple[str, ...]] | None = None,
        allow_citation_retry: bool = True,
    ) -> QueryResult:
        """Allow one citation repair, then fail closed on invalid attribution.

        Tag validation establishes that citations were actually available to
        this query. Semantic support still needs evaluation; a valid tag alone
        cannot prove that every claim is supported by its passage.
        """
        if self._settings.table_row_grounding:
            named = self._named_rows(question, resolved)
            if named.damaged:
                # A damaged-row limitation is terminal on both answer paths.
                # Coverage was checked before finalization; required=None only
                # skips answer completeness, whose repair could reuse bad cells.
                # Keep citation validation below, but permit no model retry.
                answer = _code_built(table_rows.unreadable_answer(named))
                required = None
                allow_citation_retry = False

        if self._settings.bare_citation_repair:
            answer = repair_bare_citations(answer, resolved)
        compiled = self._settings.deterministic_citations
        if compiled:
            answer, _removed = compile_citations(answer, resolved)  # attribution is built here, never regenerated
        validation = validate_citations(answer, resolved)
        invalid = bool(answer.strip()) and not validation.is_abstention and (
            validation.uncited or bool(validation.unknown_citations)
        )
        if invalid and resolved and allow_citation_retry and not compiled:
            with phase("generation"):
                answer = self._gateway.generate(
                    system=retry_system,
                    prompt=(
                        retry_prompt
                        + "\n\nYour previous answer had missing or invalid citations. "
                        "Answer again using only the supplied citation tags after "
                        "each factual claim, or use the exact abstention sentence."
                    ),
                    **self._answer_opts(),
                )
            if self._settings.bare_citation_repair:
                answer = repair_bare_citations(answer, resolved)
            validation = validate_citations(answer, resolved)

        warnings: list[str] = []
        cited_chunks = [chunk for chunk in resolved if chunk.citation_label in validation.cited_labels]
        if cited_chunks:
            try:
                self._resolver.resolve_many([chunk.chunk_id for chunk in cited_chunks])
            except ChunkNotFoundError:
                warnings.append("cited evidence is no longer available")
        if validation.uncited:
            warnings.append("answer contains no citations")
        for unknown in validation.unknown_citations:
            warnings.append(f"answer references an unknown citation: {unknown}")
        if not answer.strip():
            warnings.append("answer is empty")
        if warnings:
            answer = ABSTENTION_PHRASE
            validation = validate_citations(answer, resolved)

        citations = [
            Citation(
                citation_label=chunk.citation_label,
                chunk_id=chunk.chunk_id,
                source_display_name=chunk.source_display_name,
            )
            for chunk in resolved
            if chunk.citation_label in validation.cited_labels
        ]
        if self._settings.explicit_source_resolution and not validation.is_abstention and not warnings:
            checked = source_check(question, answer, [c for c in resolved if c.citation_label in validation.cited_labels])
            if checked:
                answer += source_note(checked)
                checked_record = checked
            else:
                checked_record = None
        else:
            checked_record = None
        if self._multi_question and not validation.is_abstention and not warnings:
            answer += multi_document_note(answer, self._partial_name)
        elif not validation.is_abstention and not warnings:
            answer += absence_note(answer)
        result = QueryResult(
            question=question, answer=answer, citations=citations,
            abstained=validation.is_abstention, validation_warnings=warnings,
            mode=mode.value, dropped_chunk_ids=list(dropped_chunk_ids or []),
            **({"doc_layer": {"source_check": checked_record}} if checked_record else {}),
        )
        if required and len(required) >= 2 and not result.abstained and not warnings:
            result = self._completeness_pass(
                result, question=question, resolved=resolved, required=required,
                retry_system=retry_system, retry_prompt=retry_prompt, mode=mode,
                dropped_chunk_ids=dropped_chunk_ids,
            )
        return result

    def _row_check(
        self, result: QueryResult, *, question: str, resolved: list[ResolvedEvidence],
        named: table_rows.NamedRows, system: str, prompt: str, dropped_chunk_ids: list[str] | None,
    ) -> QueryResult:
        """An answer about named table rows must take its numbers from those rows
        and cite a passage holding one (see `query.table_rows`). One bounded
        repair generation; if that strays too, the rows themselves are quoted."""

        def problem(candidate: QueryResult) -> tuple[list[str], bool]:
            strays = table_rows.stray_values(question, candidate.answer, named, resolved)
            cited = [c.citation_label for c in candidate.citations]
            return strays, table_rows.cites_the_row(cited, named, resolved)

        if result.abstained:
            return result
        strays, cited_row = problem(result)
        if not strays and cited_row:
            return result
        logger.warning("answer strayed from the named table row; generating once more")

        def finish(answer: str) -> QueryResult:
            return self._finalize_answer(
                question=question, answer=answer, resolved=resolved, mode=QueryMode.FAST,
                retry_system=system, retry_prompt=prompt, dropped_chunk_ids=dropped_chunk_ids,
                allow_citation_retry=False,
            )

        try:
            with phase("generation"):
                repaired = self._gateway.generate(
                    system=system, prompt=prompt + table_rows.repair_instruction(named, strays),
                    **self._answer_opts(),
                )
            candidate = finish(repaired)
            if not candidate.abstained:
                strays, cited_row = problem(candidate)
                if not strays and cited_row:
                    return candidate
        except GenerationRefusedError:
            raise
        except InferenceError:
            logger.warning("table row repair generation failed", exc_info=True)
        return finish(_code_built(table_rows.quoted_answer(named)))

    def _completeness_pass(
        self, result: QueryResult, *, question: str, resolved: list[ResolvedEvidence],
        required: list[tuple[str, ...]], retry_system: str, retry_prompt: str, mode: QueryMode,
        dropped_chunk_ids: list[str] | None,
    ) -> QueryResult:
        """Answer-level completeness for an explicit multi-document question (see `query.completeness`). The answer
        was already validated. One bounded repair generation (same authorized context, evidence sentences quoted by
        document name) when a document has a deterministic omission; the repaired answer replaces the original only
        if it validates through the normal path and omits less. Never raises; never alters citations of the kept answer."""
        try:
            report = check_completeness(question, result.answer, resolved, required)
        except Exception:  # noqa: BLE001 - a checker fault must never break an answer
            logger.exception("completeness check failed")
            return result
        if report is None:
            return result
        if report.incomplete:
            try:
                with phase("generation"):
                    repaired = self._gateway.generate(
                        system=retry_system, prompt=retry_prompt + repair_instruction(report), **self._answer_opts(),
                    )
                candidate = self._finalize_answer(
                    question=question, answer=repaired, resolved=resolved, mode=mode,
                    retry_system=retry_system, retry_prompt=retry_prompt,
                    dropped_chunk_ids=dropped_chunk_ids, allow_citation_retry=False,
                )
                if not candidate.abstained and not candidate.validation_warnings:
                    again = check_completeness(question, candidate.answer, resolved, required)
                    if again is not None and again.weight() < report.weight():
                        result, report = candidate, again
            except Exception:  # noqa: BLE001 - repair is best effort: keep the validated answer
                logger.warning("completeness repair failed; keeping the validated answer", exc_info=True)
        return result.model_copy(update={"completeness": report.metadata()})

    def _ask_agent(
        self,
        question: str,
        history: list[ConversationTurn] | None = None,
        run: RunContext | None = None,
        boundary: ResolvedScope | None = None,
        scope_sink: dict[str, Any] | None = None,
    ) -> QueryResult:
        run = run if run is not None else RunContext()
        agent = self._get_agent()
        # Same retrieval stack as the fast path (doc 05 section 8): the
        # follow-up rewrite is computed once and added as an extra query to
        # every `search_knowledge` call of this run (bound via the run context).
        standalone = self._rewrite_followup(question, history)
        run.extra_queries = [standalone] if standalone else []
        # Scope parity with the fast path: an explicitly named file restricts
        # every search_knowledge call of this run (no ambiguity note here).
        signals = self._query_signals(question, standalone, history)
        run.scope_ids = (
            list(signals.scope_version_ids)
            if signals is not None and self._settings.query_scope_enabled
            else []
        )
        scoped_to = list(signals.scope_files) if run.scope_ids and signals is not None else None
        if self._named_source_gap(signals, boundary):
            run.extra_queries = []
            run.scope_ids = []
            return self._abstain_source_unavailable(question, QueryMode.AGENT, boundary, standalone)
        effective, outside = self._combine_scope(run.scope_ids, boundary)
        if outside and boundary is not None:
            run.extra_queries = []
            run.scope_ids = []
            return self._abstain_for_scope(
                question, QueryMode.AGENT, boundary, self._outside_message(boundary),
                AbstentionReason.NO_EVIDENCE.value,
                standalone=standalone, scoped_to=None,  # the canonical name of a file outside the selection is never returned
                warning="the named file is outside the selected scope",
            )
        required = self._required_groups(signals, boundary)
        named_file = bool(run.scope_ids)
        identity = None
        if not run.scope_ids and not required:
            identity = self._identify(question, standalone, effective, boundary)
        self._note_multi(identity if identity is not None and identity.status == "resolved" else None)
        if identity is not None:
            if identity.status != "resolved":
                run.extra_queries = []
                return self._refuse_identity(question, QueryMode.AGENT, boundary, standalone, identity)
            # Every search and read of this run stays inside the named documents.
            effective = list(identity.version_ids)
            run.scope_ids = list(identity.version_ids)
            run.extra_queries = [identity.query]
            scoped_to = list(identity.file_names)
            if len(identity.groups) >= 2:
                required = list(identity.groups)
        if len(required) > max(self._top_k, 1):
            run.extra_queries = []
            run.scope_ids = []
            return self._abstain_coverage(
                question, QueryMode.AGENT, boundary, standalone, signals, TOO_MANY_SOURCES_MESSAGE,
                AbstentionReason.CONTEXT_BUDGET_EXCEEDED, "more files were named than the answer can cover",
            )
        if scope_sink is not None:
            scope_sink["ids"] = None if effective is None else list(effective)
        run.search_scope_ids = effective
        run.boundary_ids = (
            list(boundary.version_ids)
            if boundary is not None and boundary.version_ids is not None
            else None
        )

        if identity is not None:
            run.boundary_ids = list(identity.version_ids)

        with phase("prompt_assembly"):
            system_prompt = AGENT_SYSTEM_PROMPT_WITH_HISTORY if history else AGENT_SYSTEM_PROMPT
            messages_in: list = [SystemMessage(content=system_prompt)]
            for turn in history or []:
                messages_in.append(HumanMessage(content=turn.question))
                messages_in.append(AIMessage(content=turn.answer))
            messages_in.append(HumanMessage(content=question))

            initial_state = {
                "messages": messages_in,
                "iterations": 0,
                "tool_calls_made": 0,
                "blocked_calls": [],
            }
        try:
            # Each iteration is an agent + gateway (or force_tool_use) node
            # pair: 8 iterations need at most ~24 steps, under the limit of 50.
            with bind_run_context(run):
                result_state = agent.invoke(initial_state, config={"recursion_limit": 50})
        finally:
            run.extra_queries = []
            run.scope_ids = []
            run.search_scope_ids = None
            run.boundary_ids = None
        messages = result_state["messages"]

        final_ai_message = next(
            (m for m in reversed(messages) if isinstance(m, AIMessage)), None
        )
        answer = (
            str(final_ai_message.content)
            if final_ai_message is not None and not final_ai_message.tool_calls
            else ""
        )

        with phase("resolve_evidence"):
            resolved = _citations_from_agent_messages(messages, self._resolver)
        if boundary is not None and boundary.version_ids is not None:
            # Belt and braces: the tools already refuse out-of-scope reads.
            resolved = [c for c in resolved if boundary.contains(c.evidence_version_id)]
        if identity is not None:
            resolved = [c for c in resolved if c.evidence_version_id in identity.version_ids]
        regenerated: tuple[str, str] | None = None
        if required:
            # M-B4: the agent's evidence must represent every named file; add what it never read, rewrite the answer
            # from the complete context, or refuse if a named file has nothing retrievable.
            covered, supplemented = self._agent_cover_required(question, standalone, resolved, required)
            if covered is None:
                return self._abstain_coverage(
                    question, QueryMode.AGENT, boundary, standalone, signals, NO_COVERAGE_MESSAGE,
                    AbstentionReason.NO_EVIDENCE, "a named file has no retrievable evidence for this question",
                )
            if supplemented:
                protected, _ = self._represent_groups(required, covered)
                r_system, r_prompt, fitted, _dropped = self._fit_prompt(question, history, covered, protected)
                if self._represent_groups(required, fitted)[1]:
                    return self._abstain_coverage(
                        question, QueryMode.AGENT, boundary, standalone, signals, CONTEXT_TOO_SMALL_MESSAGE,
                        AbstentionReason.CONTEXT_BUDGET_EXCEEDED, "the context window cannot hold every named file",
                    )
                with phase("generation"):
                    answer = self._generate_answer(r_system, r_prompt, None)
                resolved = fitted
                regenerated = (r_system, r_prompt)
        party_passages: frozenset[str] = frozenset()
        if self._identity_first_on() and not named_file and resolved:
            answer, resolved, party_passages, rewritten = self._agent_identity_evidence(
                question, history, identity, messages, answer, resolved, required,
            )
            regenerated = rewritten or regenerated
        if self._trace_callback is not None:
            self._trace_callback({
                "event": "agent_end",
                "messages": messages,
                "iterations": result_state.get("iterations", 0),
                "tool_calls_made": result_state.get("tool_calls_made", 0),
                "blocked_calls": result_state.get("blocked_calls", []),
            })

        if scope_sink is not None:
            # R1: the answer audit needs the retrieved set on every route (it was set on the fast path only, so on the agent route a figure
            # in no passage could not be told from one in a passage that was not cited, and was never withdrawn)
            scope_sink["retrieved_passages"] = [(r.chunk_id, r.text) for r in resolved]
            scope_sink["retrieved_evidence"] = list(resolved)
        with phase("prompt_assembly"):
            retry_prompt = f"Context:\n{build_context_block(resolved)}\n\nQuestion: {question}\n\nAnswer:"

        result = self._finalize_answer(
            question=question, answer=answer, resolved=resolved,
            mode=QueryMode.AGENT,
            retry_system=regenerated[0] if regenerated else SYSTEM_PROMPT,
            retry_prompt=regenerated[1] if regenerated else retry_prompt,
            required=required,
        )
        result = self._cite_parties(result, resolved, party_passages)
        return result.model_copy(update={"standalone_query": standalone, "scoped_to": scoped_to})
