# Preserved failed df34e638 candidate. Never wired into the application.
"""Stable query API over one execution contract and shared evidence primitives.

Legacy orchestration is reproducible at Git commit 411aafe; it is not an
active fallback. Model-selected identifiers and excerpts are independently
checked before application-controlled rendering.
"""

from __future__ import annotations

import json
import logging
import re
from dataclasses import replace as dataclass_replace
from typing import Any, Callable

from langchain_core.messages import AIMessage, ToolMessage
from pydantic import BaseModel
from sqlalchemy import Engine, text

from docket.intelligence.query.authorization import authorize_query
from docket.intelligence.query.timing import phase, record_question, timed_phase
from docket.core.config import Settings
from docket.core.config import settings as default_settings
from docket.inference.providers.gateway import InferenceGateway
from docket.intelligence.query.classifier import HeuristicQueryClassifier, QueryClassifier, QueryMode
from docket.intelligence.query.conversation import ConversationTurn
from docket.intelligence.query.citations import CITATION_TAG_PATTERN
from docket.intelligence.query.scope import QueryScope, ResolvedScope, ScopeKind
from docket.intelligence.query import unified
from docket.intelligence.query.signals import QuerySignals, extract_signals, has_period, find_named_sources, load_eligible_files, load_ineligible_names, load_version_identity, may_name_a_file
from docket.knowledge.evidence.workbook_reader import WorkbookReader
from docket.knowledge.documents import identity_first
from docket.knowledge.documents.layer import flag as flag_on
from docket.knowledge.retrieval.hybrid import hybrid_search
from docket.knowledge.retrieval.resolver import ChunkNotFoundError, EvidenceResolver, ResolvedEvidence

logger = logging.getLogger(__name__)

#: Passages of each ask of a multi-part question (searched alone inside its document) that are guaranteed evidence.
ASK_RESERVE = 2

# Shown when a question names a file that cannot be searched (M-B2; flag-independent). Names nothing: the same
# text for a revoked, superseded, pending, unknown or out-of-scope file, so it cannot reveal which one it was.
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

class CitationGrant(BaseModel):
    """Authorization metadata for one final citation (additive; see
    `_citation_grants`). `resolved_chunk_id` is set only when the resolver
    mapped the cited id to a different (replacement) chunk."""

    chunk_id: str
    source_id: str
    evidence_version_id: str
    resolved_chunk_id: str | None = None

def _grant_field_ok(value: object) -> bool:
    return isinstance(value, str) and 0 < len(value) <= _MAX_GRANT_FIELD and "\x00" not in value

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
    # Shared execution contract and source-span lineage (additive wire field).
    execution: dict[str, Any] | None = None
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
    """Stable desktop/daemon API; source policy cannot be bypassed by a mode hint."""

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
        """Dependencies are shared; all per-question state lives in execution.run."""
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
        # E1b (verbatim full file name, punctuation-safe) only with the M-B1 flag on: flag off is unchanged.
        verbatim = flag_on(getattr(self._settings, "doc_identity_routing", "off")) or self._identity_first_on()
        signals = extract_signals(question, files, verbatim_names=verbatim)
        if not signals.scoped and standalone:
            alt = extract_signals(standalone, files, verbatim_names=verbatim)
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
            ns = find_named_sources(text_, names, ineligible)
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
    ) -> QueryResult:
        """Execute one grounded query; keep the desktop/daemon signature stable.

        Results are emitted only after source/reference checks. ``mode`` remains
        an interface hint; it cannot bypass the shared authorization contract.
        """
        from docket.intelligence.query.execution import run
        return run(self, question, mode, history, scope)

    # -- unified engine (settings.unified_engine_enabled, default on) -----------------------------------------------
    # Composes the existing routes; adds no retrieval of its own. See `docket.intelligence.query.unified`.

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
                    resolved_chunk_id=rid if rid != c.chunk_id else None,
                ))
            return grants
        except Exception:  # noqa: BLE001 -- metadata is advisory; never fail an answer
            return []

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
        except Exception as exc:
            from docket.intelligence.tables.errors import Refusal
            raise Refusal("unresolved_selection", "document identity could not be resolved safely") from exc
        if scope_ids is not None and not set(found.version_ids) <= set(scope_ids):
            logger.warning("document identity resolution left the scope; ignored")
            return None
        if found.status == "unknown" and boundary is not None and boundary.kind == ScopeKind.DOCUMENTS:
            # The user picked the documents by hand: that selection says which documents the question is about.
            return None
        return None if found.status == "none" else found

    def _hybrid_ranked(self, question: str, standalone: str | None, scope_ids: list[str] | None, top_k: int | None = None):
        return hybrid_search(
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
