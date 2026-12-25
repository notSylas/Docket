"""Hybrid retrieval: lexical (FTS5) + semantic (LanceDB) search fused via
Reciprocal Rank Fusion (RRF).

This replaces `archive/spike/query.py`'s CLI-only, hardcoded-path version with a
library-shaped one: callers pass in an already-open SQLAlchemy `Engine`
(pointed at the `fts_chunks` FTS5 table), an already-open LanceDB `table`
(the `chunks` vector table -- see `docket.knowledge.index.vector_index`), and an
`InferenceGateway` for embedding the query.

`reciprocal_rank_fusion` itself is a pure function with no I/O: it operates
on plain lists of chunk_id strings, which keeps it trivially unit-testable
independent of any real search backend. `fts_search`/`vector_search`/
`hybrid_search` are the thin I/O-touching orchestration layer built on top.

Visual retrieval checkpoint 3 adds a third, optional leg: `visual_search`
queries the `pages` LanceDB table (per-page VLM descriptions -- see
`docket.knowledge.index.visual_index`) for nearest-neighbor pages, then resolves each
surviving page down to real chunk_ids via `Chunk.page_start`/`page_end`
(checkpoint 1's page provenance) before handing them to RRF, which never
operates on anything but chunk_id lists. This leg only runs when a caller
explicitly passes a `page_table` into `hybrid_search` -- gated end-to-end by
`settings.visual_index_enabled` at the wiring layer (`QueryService`/
`cli/context.py`), not in this module.
"""

from __future__ import annotations

from docket.knowledge.retrieval.authorization import restrict_versions

import json
import re
from dataclasses import dataclass
from itertools import zip_longest
from typing import Any

from sqlalchemy import Engine, bindparam, text

from docket.core.config import settings
from docket.core.db.models import SourceStatus, VersionStatus
from docket.knowledge.index.manifest import IndexManifestGuard
from docket.knowledge.index import tuning
from docket.knowledge.index.vector_index import _sql_in_list
from docket.inference.providers.gateway import InferenceGateway, format_query_for_embedding

_DEFAULT_RRF_K = 60

# A short, defensible English stopword list -- articles, forms of "be",
# wh-words, and a handful of common prepositions/conjunctions. Deliberately
# NOT exhaustive: over-stripping risks discarding a term that's actually
# informative for a niche question, and the goal here is just to stop a
# natural-language question's function words from starving out its content
# words when every remaining term is OR'd together (see
# `_sanitize_fts_query`). Includes "and"/"or"/"not" -- these double as FTS5
# boolean operators, so dropping them (on top of quoting every surviving
# term below) means a question that happens to contain them as plain English
# words never risks being parsed as FTS5 syntax.
_FTS_STOPWORDS = frozenset(
    {
        "a", "an", "the",
        "is", "are", "was", "were", "be", "been", "being",
        "what", "which", "who", "whom", "whose", "when", "where", "why", "how",
        "of", "to", "in", "on", "at", "by", "for", "with", "from", "as", "into",
        "and", "or", "not",
        "do", "does", "did",
        "this", "that", "these", "those",
    }
)

_WORD_RE = re.compile(r"\w+")

# A number written with thousands separators: digit groups of exactly three
# after each comma (`1,234.56`, `6,545,000`, `-1,234`). Lists such as "1,2,3"
# or "1,234,5" do not match (a group of 3 must follow every comma, and the
# number must not continue with `,<digit>`).
_GROUPED_NUMBER_RE = re.compile(r"(?<![\w.,])-?\d{1,3}(?:,\d{3})+(?:\.\d+)?(?![\w])(?!,\d)(?!\.\d)")


def number_forms(text: str) -> list[str]:
    """Raw-stored forms of the grouped numbers in `text` (`1,234.56` ->
    `1234.56`, `6,545,000` -> `6545000`), in order, deduplicated. Workbook
    cells are stored without separators, so a query written with them would
    otherwise tokenise into pieces ("1", "234", "56") that match nothing.
    Empty when `text` has no grouped number (non-numeric text is never
    touched)."""
    forms: list[str] = []
    for match in _GROUPED_NUMBER_RE.finditer(text):
        form = match.group(0).replace(",", "")
        if form not in forms:
            forms.append(form)
    return forms


def with_number_forms(text: str) -> str:
    """`text` followed by the raw forms of its grouped numbers (unchanged when
    it has none). Used as the vector query text so the embedding sees both."""
    forms = number_forms(text)
    return f"{text} {' '.join(forms)}" if forms else text


@dataclass(frozen=True)
class RankedChunk:
    chunk_id: str
    score: float  # the fused RRF score
    # True when the chunk is provisional (its version is TEXT_READY: found by
    # the keyword leg only, not yet fully indexed). Set by `hybrid_search`.
    provisional: bool = False


def reciprocal_rank_fusion(
    ranked_lists: list[list[str]], k: int = _DEFAULT_RRF_K
) -> list[RankedChunk]:
    """Fuse multiple ranked lists of chunk_ids via Reciprocal Rank Fusion.

    score(chunk_id) = sum over lists containing it of 1 / (k + rank + 1),
    where `rank` is the chunk_id's 0-based position in that list. A chunk_id
    appearing in only one list still gets a (smaller) score; chunk_ids not
    present in any list don't appear in the output. Pure function -- no I/O,
    no dependency on any search backend -- so it's fast and easy to unit test
    with hand-crafted rank lists.
    """
    scores: dict[str, float] = {}
    for ranked in ranked_lists:
        for rank, chunk_id in enumerate(ranked):
            scores[chunk_id] = scores.get(chunk_id, 0.0) + 1.0 / (k + rank + 1)
    ranked_chunks = [RankedChunk(chunk_id=cid, score=score) for cid, score in scores.items()]
    ranked_chunks.sort(key=lambda rc: rc.score, reverse=True)
    return ranked_chunks


def _sanitize_fts_query(query: str) -> str:
    """Turn a natural-language question into a safe FTS5 MATCH query.

    The naive approach (AND-ing every alphanumeric token together) fails
    badly on real questions: function words like "what"/"the"/"is" are
    ANDed in right alongside the content words, so a question like "What
    are the six user journeys defined in the PRD" requires "what" AND
    "are" AND "the" AND ... AND "journeys" AND ... to all appear in one
    chunk -- which usually returns zero rows, silently collapsing hybrid
    retrieval to vector-only (this was measured: 11/11 classifiable
    failures in the first accuracy-milestone baseline were retrieval
    misses). Bare `and`/`or`/`not` are also FTS5 boolean operators, so an
    unquoted question containing them as ordinary English words risked a
    syntax error or a mis-parsed query.

    This version: lowercases, tokenizes on `\\w+` (matching the ingest-side
    tokenizer's own word-splitting, including on ids like "J-01" ->
    "j"/"01"), drops a short stopword list (`_FTS_STOPWORDS`, which
    includes and/or/not), double-quotes each remaining term (a quoted FTS5
    phrase can never be parsed as an operator, belt-and-suspenders even
    for terms the stopword list doesn't catch), and ORs them together --
    any one content word matching is enough to surface a candidate chunk,
    with the vector side and RRF fusion in `hybrid_search` supplying the
    precision. If every token is a stopword (or the query is empty/query
    is all punctuation), falls back to the unfiltered token list rather
    than emit an empty MATCH query (which FTS5 would reject) or silently
    return nothing.
    """
    words = _WORD_RE.findall(query.lower())
    forms = number_forms(query)
    if forms:
        # Keep the original pieces and add the raw-stored form's tokens.
        extra = _WORD_RE.findall(" ".join(forms).lower())
        words = words + [w for w in extra if w not in words]
    terms = [w for w in words if w not in _FTS_STOPWORDS]
    if not terms:
        terms = words
    return " OR ".join(f'"{term}"' for term in terms)


# M3 -- revoked/servable-version correctness: a source can be revoked (its
# `Source.status` flips away from ACTIVE via `SourceManager.deactivate_source`)
# and an `EvidenceVersion` is only servable at query time while its `status`
# is `READY` -- `PENDING` (not yet processed), `FAILED` (processing raised),
# and `SUPERSEDED` (newer content stored for the same file) are all
# excluded, per Upgrade doc 03 section 4. Neither leg of hybrid search is
# allowed to surface a chunk from a non-ACTIVE source or a non-READY
# evidence version, regardless of how well it ranks lexically or
# semantically -- the CLI tells the user a revoked source's "evidence is no
# longer searched", and that has to actually be true. `fts_chunks` has no
# `source_id`/`evidence_version_id` columns of its own (see
# `docket.knowledge.index.fts_index`'s module docstring), but it lives in the
# same SQLite database as the `chunks`/`sources`/`evidence_versions` ORM
# tables (both are reached through the same `Engine`), so the FTS query below
# joins straight through to them. `SourceStatus.ACTIVE`/`VersionStatus.READY`
# are intentionally the only statuses treated as searchable, and their
# `.name` ("ACTIVE"/"READY") is what SQLAlchemy's `Enum` type actually
# persists in the `status` columns (verified against a real migrated DB), not
# `.value` ("active"/"ready").
_FTS_SEARCH_SQL = text(
    "SELECT fts_chunks.chunk_id FROM fts_chunks "
    "JOIN chunks ON chunks.id = fts_chunks.chunk_id "
    "JOIN sources ON sources.id = chunks.source_id "
    "JOIN evidence_versions ON evidence_versions.id = chunks.evidence_version_id "
    "WHERE fts_chunks MATCH :query "
    "AND sources.status = :active_status "
    "AND evidence_versions.status IN (:ready_status, :text_ready_status) "
    "ORDER BY bm25(fts_chunks) LIMIT :limit"
)


_FTS_SEARCH_SCOPED_SQL = text(
    "SELECT fts_chunks.chunk_id FROM fts_chunks "
    "JOIN chunks ON chunks.id = fts_chunks.chunk_id "
    "JOIN sources ON sources.id = chunks.source_id "
    "JOIN evidence_versions ON evidence_versions.id = chunks.evidence_version_id "
    "WHERE fts_chunks MATCH :query "
    "AND sources.status = :active_status "
    "AND evidence_versions.status IN (:ready_status, :text_ready_status) "
    "AND evidence_versions.id IN :scope_version_ids "
    "ORDER BY bm25(fts_chunks) LIMIT :limit"
).bindparams(bindparam("scope_version_ids", expanding=True))


def _fts_search_large_scope(
    engine: Engine, params: dict[str, Any], top_k: int, scope: set[str]
) -> list[str]:
    """Use one JSON parameter to constrain large scopes before ranking/access.

    SQLite's JSON table function avoids the bound-variable limit. A database
    lacking it fails closed; there is no unscoped retry.
    """
    scoped = text(str(_FTS_SEARCH_SQL).replace(
        "ORDER BY", "AND evidence_versions.id IN (SELECT value FROM json_each(:scope_json)) ORDER BY"))
    with engine.connect() as conn:
        rows = conn.execute(scoped, {**params, "limit": top_k, "scope_json": json.dumps(sorted(scope))})
        return [row[0] for row in rows]


def fts_search(
    engine: Engine, query: str, top_k: int, scope_version_ids: list[str] | None = None
) -> list[str]:
    """Run an FTS5 MATCH query against `fts_chunks`, returning chunk_ids
    ranked by `bm25()` (best/lowest-scoring match first).

    Joins through to `chunks`/`sources`/`evidence_versions` so a revoked
    source's chunks or a superseded evidence version's chunks are excluded
    *before* `ORDER BY .. LIMIT ..` runs -- they never occupy one of the
    `top_k` slots that an active, current chunk could otherwise take (see
    the module-level comment above `_FTS_SEARCH_SQL`).

    `scope_version_ids` (explicit file scoping, doc 05 section 6) adds
    `evidence_versions.id IN (...)` to the same SQL, so the restriction applies
    before `ORDER BY .. LIMIT ..`. `None` runs the unscoped statement above
    unchanged; an empty list matches nothing.
    """
    scope_version_ids = restrict_versions(scope_version_ids)
    sanitized = _sanitize_fts_query(query).strip()
    if not sanitized:
        return []
    params: dict[str, Any] = {
        "query": sanitized,
        "limit": top_k,
        "active_status": SourceStatus.ACTIVE.name,
        "ready_status": VersionStatus.READY.name,
        # Tiered indexing: TEXT_READY versions (provisional, FTS-only chunks)
        # are eligible for the keyword leg ONLY. Every vector/visual helper
        # below keeps READY as the sole servable status.
        "text_ready_status": VersionStatus.TEXT_READY.name,
    }
    statement = _FTS_SEARCH_SQL
    if scope_version_ids is not None:
        if not scope_version_ids:
            return []
        if (
            len(scope_version_ids) > _FTS_SCOPE_IN_MAX
            and tuning.eligibility_mode() == "scalable"
        ):
            return _fts_search_large_scope(engine, params, top_k, set(scope_version_ids))
        statement = _FTS_SEARCH_SCOPED_SQL
        params["scope_version_ids"] = list(scope_version_ids)
    with engine.connect() as conn:
        rows = conn.execute(statement, params)
        return [row[0] for row in rows]


_ALLOWED_CHUNK_IDS_SQL = text(
    "SELECT chunks.id FROM chunks "
    "JOIN sources ON sources.id = chunks.source_id "
    "JOIN evidence_versions ON evidence_versions.id = chunks.evidence_version_id "
    "WHERE chunks.id IN :chunk_ids "
    "AND sources.status = :active_status "
    "AND evidence_versions.status = :ready_status"
).bindparams(bindparam("chunk_ids", expanding=True))


def _filter_active_and_current(engine: Engine, chunk_ids: list[str]) -> list[str]:
    """Filter `chunk_ids` (in-place order preserved) down to those whose
    source is ACTIVE and whose evidence version is servable (`status ==
    READY`).

    The LanceDB vector table carries only `evidence_version_id`, not status,
    so `vector_search` pre-filters on the eligible version ids
    (`_search_eligible`) and this chunk-level check is a second line of
    defense against the real `chunks`/`sources`/`evidence_versions` rows.
    """
    if not chunk_ids:
        return []
    with engine.connect() as conn:
        rows = conn.execute(
            _ALLOWED_CHUNK_IDS_SQL,
            {
                "chunk_ids": chunk_ids,
                "active_status": SourceStatus.ACTIVE.name,
                "ready_status": VersionStatus.READY.name,
            },
        )
        allowed = {row[0] for row in rows}
    return [chunk_id for chunk_id in chunk_ids if chunk_id in allowed]


_ELIGIBLE_VERSION_IDS_SQL = text(
    "SELECT evidence_versions.id FROM evidence_versions "
    "JOIN sources ON sources.id = evidence_versions.source_id "
    "WHERE sources.status = :active_status "
    "AND evidence_versions.status = :ready_status"
)


def _eligible_version_ids(engine: Engine) -> list[str]:
    """Ids of every READY evidence version of an ACTIVE source -- the only
    versions whose index rows may occupy a vector/visual top-k slot. Used as
    a LanceDB pre-filter so top-k is drawn from eligible rows only."""
    with engine.connect() as conn:
        rows = conn.execute(
            _ELIGIBLE_VERSION_IDS_SQL,
            {
                "active_status": SourceStatus.ACTIVE.name,
                "ready_status": VersionStatus.READY.name,
            },
        )
        return [row[0] for row in rows]


def _search_eligible_legacy(
    table: Any,
    engine: Engine,
    query_vector: list[float],
    top_k: int,
    scope_version_ids: list[str] | None = None,
) -> list:
    """Nearest-neighbor search over `table` restricted (pre-filter, before
    top-k) to rows whose `evidence_version_id` is currently eligible -- and,
    with `scope_version_ids`, also inside that scope (an intersection, so a
    scope can never widen eligibility)."""
    version_ids = _eligible_version_ids(engine)
    if scope_version_ids is not None:
        allowed = set(scope_version_ids)
        version_ids = [v for v in version_ids if v in allowed]
    if not version_ids:
        return []
    return (
        table.search(query_vector)
        .where(f"evidence_version_id IN ({_sql_in_list(version_ids)})", prefilter=True)
        .limit(top_k)
        .to_list()
    )


# --- Eligibility at scale ---------------------------------------------------
#
# The legacy path (DOCKET_ELIGIBILITY_MODE=legacy) loads EVERY eligible version
# id from SQLite and pastes them into one `evidence_version_id IN (...)`
# predicate: O(files) per query in both time and string size (100k+ files =
# multi-MB predicates). Options weighed for the replacement:
#
#   A. Coarse LanceDB prefilter on `source_id` (few values: one per indexed
#      folder) + over-fetch + exact SQLite state check of the returned
#      candidates, widening the fetch if too few survive.
#   B. Denormalise a state column into LanceDB, updated on every transition
#      (READY, supersede, revoke, purge). Rejected: a second source of truth
#      that must be kept in sync across ~6 write paths; a missed update either
#      leaks revoked content or hides valid content, and updating rows is a
#      full-column rewrite on a multi-million-row table.
#   C. Bounded IN list with fallback. Still O(files) in the common case.
#
# A is chosen: SQLite stays the single source of truth for state, so a
# revoked/superseded/failed/pending version can never be served regardless of
# what the vector table holds (it is verified per query on <= a few hundred
# candidate versions via the primary key). Ineligible rows are normally absent
# from LanceDB anyway (supersede/revoke/purge delete them), so over-fetch of
# 3x almost always fills top_k in one round; if not, the fetch widens 4x per
# round, and after the last round we fall back to the legacy exact path
# (correctness over speed). Scope filters: a small scope is pushed into the
# LanceDB prefilter exactly; all explicit scopes are applied before materialization
# (the same widen-then-fallback loop).
_OVERFETCH = 3
_WIDEN = 4
_MAX_ROUNDS = 3
_SOURCE_IN_MAX = 256
_FTS_SCOPE_IN_MAX = 5000

_SOURCE_STATUS_SQL = text("SELECT id, status FROM sources")


def _source_filter(engine: Engine) -> tuple[list[str], str | None]:
    """(active source ids, coarse LanceDB predicate or None). The predicate is
    omitted when every source is active (it would exclude nothing) or there are
    too many sources to list; the exact SQLite check does the real work."""
    with engine.connect() as conn:
        rows = conn.execute(_SOURCE_STATUS_SQL).all()
    active = [r[0] for r in rows if r[1] == SourceStatus.ACTIVE.name]
    if len(active) == len(rows) or len(active) > _SOURCE_IN_MAX or not active:
        return active, None
    return active, f"source_id IN ({_sql_in_list(active)})"


def _eligible_among(engine: Engine, version_ids: list[str]) -> set[str]:
    allowed: set[str] = set()
    for i in range(0, len(version_ids), 5000):
        allowed.update(_filter_active_and_current_versions(engine, version_ids[i : i + 5000]))
    return allowed


def _ann_search(table: Any, query_vector: list[float]):
    query = table.search(query_vector)
    try:
        query = query.nprobes(tuning.ann_nprobes()).refine_factor(tuning.ann_refine_factor())
    except Exception:  # noqa: BLE001 -- flat table / older client: knobs don't apply
        pass
    return query


def _search_eligible_scalable(
    table: Any,
    engine: Engine,
    query_vector: list[float],
    top_k: int,
    scope_version_ids: list[str] | None = None,
) -> list:
    active, source_where = _source_filter(engine)
    if not active:
        return []
    wheres = [source_where] if source_where else []
    if scope_version_ids is not None:
        if not scope_version_ids:
            return []
        # Authorization is always a prefilter, including large selections.
        wheres.append(f"evidence_version_id IN ({_sql_in_list(sorted(set(scope_version_ids)))})")
    where = " AND ".join(wheres) if wheres else None

    fetch = max(top_k, 1) * _OVERFETCH
    for _ in range(_MAX_ROUNDS):
        query = _ann_search(table, query_vector)
        if where:
            query = query.where(where, prefilter=True)
        # Do not materialize bodies from stale candidate versions before the
        # authoritative SQLite eligibility check below.
        if hasattr(query, "select"):
            fields = [n for n in ("chunk_id", "source_id", "evidence_version_id", "page_no") if n in table.schema.names]
            query = query.select(fields)
        else:
            return _search_eligible_legacy(table, engine, query_vector, top_k, scope_version_ids)
        rows = query.limit(fetch).to_list()
        versions = list(dict.fromkeys(r["evidence_version_id"] for r in rows if r["evidence_version_id"]))
        allowed = _eligible_among(engine, versions)
        good = [
            r
            for r in rows
            if r["evidence_version_id"] in allowed
        ]
        exhausted = len(rows) < fetch
        if len(good) >= top_k or exhausted:
            return good[:top_k]
        fetch *= _WIDEN
    return _search_eligible_legacy(table, engine, query_vector, top_k, scope_version_ids)


def _search_eligible(
    table: Any,
    engine: Engine,
    query_vector: list[float],
    top_k: int,
    scope_version_ids: list[str] | None = None,
) -> list:
    """Nearest-neighbor search over `table` restricted to rows whose evidence
    version is currently eligible (source ACTIVE, version READY) -- and, with
    `scope_version_ids`, also inside that scope (an intersection, so a scope
    can never widen eligibility). See the block comment above for the modes."""
    if tuning.eligibility_mode() == "legacy":
        return _search_eligible_legacy(table, engine, query_vector, top_k, scope_version_ids)
    return _search_eligible_scalable(table, engine, query_vector, top_k, scope_version_ids)


def vector_search(
    table: Any,
    engine: Engine,
    gateway: InferenceGateway,
    query: str,
    top_k: int,
    manifest_guard: IndexManifestGuard | None = None,
    scope_version_ids: list[str] | None = None,
) -> list[str]:
    """Embed `query` via `gateway` and run a nearest-neighbor search against
    `table` (a LanceDB `chunks` table), returning chunk_ids ranked by vector
    similarity (best match first).

    The search is pre-filtered in LanceDB on `evidence_version_id` (see
    `_search_eligible`), so stale/non-READY/revoked rows can't crowd valid ones
    out of the `top_k`. `_filter_active_and_current` still runs afterwards as
    defense in depth (e.g. a chunk row whose own state diverged).

    With a `manifest_guard`, raises `IndexManifestMismatchError` when the
    index manifest disagrees with the configured embedding model."""
    scope_version_ids = restrict_versions(scope_version_ids)
    query_vector = gateway.embed(format_query_for_embedding(with_number_forms(query)))
    if manifest_guard is not None:
        manifest_guard.check_query(len(query_vector))
    results = _search_eligible(table, engine, query_vector, top_k, scope_version_ids)
    chunk_ids = [row["chunk_id"] for row in results]
    return _filter_active_and_current(engine, chunk_ids)


_ALLOWED_EVIDENCE_VERSION_IDS_SQL = text(
    "SELECT evidence_versions.id FROM evidence_versions "
    "JOIN sources ON sources.id = evidence_versions.source_id "
    "WHERE evidence_versions.id IN :evidence_version_ids "
    "AND sources.status = :active_status "
    "AND evidence_versions.status = :ready_status"
).bindparams(bindparam("evidence_version_ids", expanding=True))


def _filter_active_and_current_versions(
    engine: Engine, evidence_version_ids: list[str]
) -> list[str]:
    """Filter `evidence_version_ids` (order preserved) down to those whose
    source is ACTIVE and which are themselves servable (`status == READY`) --
    the same non-negotiable invariant `_filter_active_and_current` enforces
    for chunk_ids, applied here directly to evidence_version_ids.

    `visual_search`'s page results come back keyed by
    `(evidence_version_id, page_no)`, not chunk_id -- there's no chunk to
    filter yet at that point, so a revoked/non-READY evidence_version_id
    has to be dropped here, *before* it's ever used to look up chunks (a
    superseded or not-yet-processed version's chunks would otherwise be
    found and returned as if they were servable, defeating the point of
    filtering at all).
    """
    if not evidence_version_ids:
        return []
    with engine.connect() as conn:
        rows = conn.execute(
            _ALLOWED_EVIDENCE_VERSION_IDS_SQL,
            {
                "evidence_version_ids": evidence_version_ids,
                "active_status": SourceStatus.ACTIVE.name,
                "ready_status": VersionStatus.READY.name,
            },
        )
        allowed = {row[0] for row in rows}
    return [ev_id for ev_id in evidence_version_ids if ev_id in allowed]


# A page maps to zero, one, or several chunks -- whichever chunks'
# page_start/page_end span (inclusive) covers that page number. `page_start
# IS NOT NULL` excludes pre-checkpoint-1 chunks (page_start/page_end both
# NULL) rather than matching them spuriously; `ORDER BY ordinal` returns them
# in document order, which is also the natural "best first" order for a
# single page's chunks (there's no independent per-chunk visual-relevance
# score to rank by).
_CHUNKS_FOR_PAGE_SQL = text(
    "SELECT chunks.id, chunks.text FROM chunks "
    "WHERE chunks.evidence_version_id = :evidence_version_id "
    "AND chunks.page_start IS NOT NULL "
    "AND chunks.page_start <= :page_no "
    "AND chunks.page_end >= :page_no "
    "ORDER BY chunks.ordinal"
)


def visual_search(
    page_table: Any,
    engine: Engine,
    gateway: InferenceGateway,
    query: str,
    top_k: int,
    manifest_guard: IndexManifestGuard | None = None,
    scope_version_ids: list[str] | None = None,
) -> list[str]:
    """Embed `query` via `gateway` and run a nearest-neighbor search against
    `page_table` (a LanceDB `pages` table -- see `docket.knowledge.index.visual_index`),
    resolving each surviving page down to real chunk_ids and returning them
    ranked best-page-first (a page's own chunks, when it has several, are
    ordered by `ordinal` within that page -- there's no finer-grained score).

    `page_table` may be `None` (the `pages` table hasn't been created yet,
    e.g. `visual_index_enabled` was just turned on but nothing has been
    re-ingested with it since) -- returns `[]` gracefully in that case,
    mirroring `LanceIndexWriter`/`LancePageIndexWriter`'s own "table not
    found" -> `None` behavior rather than raising.

    Filtering happens twice, matching the paranoia level `fts_search`'s SQL
    join already has: first at the evidence_version level (via
    `_filter_active_and_current_versions`), *before* any page is resolved to
    chunks -- a revoked/superseded evidence_version_id must never be used to
    look up chunks at all -- then again at the chunk level (via
    `_filter_active_and_current`) on the resolved chunk_ids themselves,
    belt-and-suspenders in case a chunk row's own status has since diverged
    from its evidence_version's.

    Chunk_ids are deduped across pages (a chunk spanning two visually
    retrieved pages would otherwise appear twice), preserving first-seen
    (best) rank order -- `reciprocal_rank_fusion` scores a ranked list by
    position, so a duplicate would double-count that chunk's rank contribution
    if left in.
    """
    scope_version_ids = restrict_versions(scope_version_ids)
    if page_table is None:
        return []

    query_vector = gateway.embed(format_query_for_embedding(with_number_forms(query)))
    if manifest_guard is not None:
        manifest_guard.check_query(len(query_vector))
    results = _search_eligible(page_table, engine, query_vector, top_k, scope_version_ids)
    pairs = [(row["evidence_version_id"], row["page_no"]) for row in results]
    if not pairs:
        return []

    allowed_versions = set(
        _filter_active_and_current_versions(engine, [ev_id for ev_id, _ in pairs])
    )
    surviving_pairs = [pair for pair in pairs if pair[0] in allowed_versions]
    if not surviving_pairs:
        return []

    words = set(_page_words(query))
    pages: list[list[str]] = []
    with engine.connect() as conn:
        for evidence_version_id, page_no in surviving_pairs:
            rows = conn.execute(
                _CHUNKS_FOR_PAGE_SQL,
                {"evidence_version_id": evidence_version_id, "page_no": page_no},
            ).fetchall()
            # the page matched as an image, so within it the chunk sharing more of the question comes first
            # (document order breaks ties)
            ranked = sorted(rows, key=lambda row: -len(words & set(_page_words(row[1]))))
            pages.append([row[0] for row in ranked])

    # one chunk from each page in turn, so a long first page cannot push every later page down
    resolved = [chunk_id for turn in zip_longest(*pages) for chunk_id in turn if chunk_id is not None]
    return _filter_active_and_current(engine, list(dict.fromkeys(resolved)))


def _page_words(value: str | None) -> list[str]:
    return [w for w in re.findall(r"\w+", (value or "").casefold()) if len(w) > 2 and w not in _FTS_STOPWORDS]


def hybrid_search(
    *,
    engine: Engine,
    table: Any,
    gateway: InferenceGateway,
    query: str,
    top_k: int = settings.default_top_k,
    page_table: Any | None = None,
    manifest_guard: IndexManifestGuard | None = None,
    extra_queries: list[str] | None = None,
    scope_version_ids: list[str] | None = None,
    pool_k: int | None = None,
    trace: Any | None = None,
    trace_stage: str = "search",
) -> list[RankedChunk]:
    """Run lexical and semantic search (each requesting `top_k` results) and
    fuse them via Reciprocal Rank Fusion, returning the top `top_k` fused
    results.

    Both legs already exclude revoked-source/non-current-version chunks
    (`fts_search`'s SQL join, `vector_search`'s post-filter), so the fused
    result inherits that guarantee for free -- RRF only ever combines
    chunk_ids that were present in one of the input lists.

    `page_table` is optional and defaults to `None`, in which case this is
    exactly the 2-way (FTS + vector) fusion this function has always done --
    `visual_search` isn't even called, so passing nothing here is
    byte-for-byte identical to this checkpoint never having existed. When a
    `page_table` (the `pages` LanceDB table) is given, `visual_search` also
    runs against it and its resolved chunk_ids are fused in as a third
    ranked list, so a chunk_id that only the visual retriever surfaced can
    still win a spot in the final result.

    `extra_queries` (e.g. a follow-up's standalone rewrite) adds more queries:
    every leg (FTS, vector, and visual when enabled) runs for each one at the
    same per-leg `top_k`, and ALL resulting lists enter one fusion, still
    returning `top_k`. A chunk found by several lists is scored once per list
    by RRF (output ids are unique). Queries equal to an earlier one (after
    stripping) or empty are skipped; with none left this is exactly the
    single-query behaviour.

    `scope_version_ids` (explicit file scoping, doc 05 section 6) restricts
    EVERY leg to those evidence versions BEFORE its top-k (FTS SQL `IN`,
    vector/visual prefilter intersected with the eligible set), so the top-k is
    drawn from inside the scope. `None` (the default) leaves every leg's call
    exactly as it was without scoping; an empty list returns nothing.

    `pool_k` (default `None`) decouples the per-leg request size from the fused
    cut: when given, every leg requests `pool_k` results and the RRF-fused list
    is still cut to `top_k`. `None` keeps every leg at `top_k` (unchanged)."""
    scope_version_ids = restrict_versions(scope_version_ids)
    leg_k = pool_k if pool_k is not None else top_k
    scope_kw: dict[str, Any] = (
        {"scope_version_ids": list(scope_version_ids)} if scope_version_ids is not None else {}
    )
    queries = [query]
    for extra in extra_queries or []:
        if extra.strip() and extra.strip() not in {q.strip() for q in queries}:
            queries.append(extra)
    ranked_lists: list[list[str]] = []
    legs: list[tuple[str, int]] = []  # (leg name, query index) per ranked list, for the opt-in diagnostic trace only
    for qi, q in enumerate(queries):
        ranked_lists.append(fts_search(engine, q, leg_k, **scope_kw))
        legs.append(("fts", qi))
        ranked_lists.append(vector_search(table, engine, gateway, q, leg_k, manifest_guard, **scope_kw))
        legs.append(("vector", qi))
        if page_table is not None:
            ranked_lists.append(
                visual_search(page_table, engine, gateway, q, leg_k, manifest_guard, **scope_kw)
            )
            legs.append(("visual", qi))
    fused = reciprocal_rank_fusion(ranked_lists)[:top_k]
    if trace is not None:
        try:  # diagnostics never change or fail a search
            for (name, qi), ids in zip(legs, ranked_lists):
                trace.retrieval_leg(trace_stage, name, qi, list(ids))
        except Exception:  # noqa: BLE001
            pass
    return flag_provisional(engine, fused)


_PROVISIONAL_SQL = text(
    "SELECT chunks.id FROM chunks WHERE chunks.id IN :ids AND chunks.provisional = 1"
).bindparams(bindparam("ids", expanding=True))


def flag_provisional(engine: Engine, ranked: list[RankedChunk]) -> list[RankedChunk]:
    """Mark the ranked chunks that are provisional (one primary-key query on
    the few fused results). Everything else is returned untouched."""
    if not ranked or engine is None:
        return ranked
    try:
        with engine.connect() as conn:
            flagged = {
                r[0] for r in conn.execute(_PROVISIONAL_SQL, {"ids": [rc.chunk_id for rc in ranked]})
            }
    except Exception:  # noqa: BLE001 -- advisory flag; a pre-0016 schema just has none
        return ranked
    if not flagged:
        return ranked
    return [
        RankedChunk(rc.chunk_id, rc.score, provisional=True) if rc.chunk_id in flagged else rc
        for rc in ranked
    ]


_MAX_TABLE_CHUNKS_PER_CAPTION = 3
_MAX_TABLE_CHUNKS_ADDED = 4
_CAPTION_ID = re.compile(r"^\s*(?:Table|Schedule|Exhibit)\s+([A-Za-z0-9]+(?:[-.][A-Za-z0-9]+)*)", re.IGNORECASE)
_CAPTION_UNITS_SQL = text(
    "SELECT chunks.id, chunks.evidence_unit_id, chunks.evidence_version_id, chunks.text, evidence_units.locator_json "
    "FROM chunks JOIN evidence_units ON evidence_units.id = chunks.evidence_unit_id WHERE chunks.id IN :ids AND chunks.evidence_version_id IN :versions"
).bindparams(bindparam("ids", expanding=True), bindparam("versions", expanding=True))
_UNIT_TABLE_CHUNKS_SQL = text(
    "SELECT id, text FROM chunks WHERE evidence_unit_id = :unit AND evidence_version_id = :version ORDER BY ordinal"
)


def expand_table_captions(
    engine: Engine,
    ranked: list[RankedChunk],
    question: str,
    top_k: int,
    scope_version_ids: list[str] | None = None,
) -> list[RankedChunk]:
    """Bring in the table a retrieved caption names (flag `pdf_table_caption_context`).

    When a retrieved chunk holds only a table's printed caption (no table rows) and the question names that table
    ("Table I-A"), the table-row chunks of the SAME evidence unit are added right after it (at most
    `_MAX_TABLE_CHUNKS_PER_CAPTION` per caption, `_MAX_TABLE_CHUNKS_ADDED` in all), and the list is cut back to
    `top_k` by dropping the lowest-ranked other chunks (never the caption or the added rows). Chunks come from the caption's own evidence version (already in
    scope when it was retrieved), are checked for an active source and a ready version, and keep their own ids, so
    nothing about scope or citations changes. Nothing is added when no caption chunk is retrieved, when the question
    does not name its table, or when the caption chunk already carries rows.
    """
    scope_version_ids = restrict_versions(scope_version_ids)
    if not ranked or engine is None or not question:
        return ranked
    with engine.connect() as conn:
        versions = set(_eligible_version_ids(engine))
        if scope_version_ids is not None:
            versions.intersection_update(scope_version_ids)
        rows = conn.execute(_CAPTION_UNITS_SQL, {"ids": [rc.chunk_id for rc in ranked], "versions": sorted(versions)}).fetchall()
    info = {row[0]: row for row in rows}
    present = {rc.chunk_id for rc in ranked}
    out: list[RankedChunk] = []
    added = 0
    keep: set[str] = set()  # expanded caption chunks and the table chunks added after them
    for rc in ranked:
        out.append(rc)
        row = info.get(rc.chunk_id)
        if row is None or added >= _MAX_TABLE_CHUNKS_ADDED or any(line.startswith("|") for line in row[3].split("\n")):
            continue
        try:
            context = json.loads(row[4] or "{}").get("context") or []
        except (ValueError, AttributeError):
            continue
        ident = next((m.group(1) for m in (_CAPTION_ID.match(str(c)) for c in context) if m), None)
        named = rf"(?<![\w-])(?:Table|Schedule|Exhibit)\s+{re.escape(ident)}(?![\w-])" if ident else None
        # The question names the table AND this chunk is the one that prints its caption (not a footnote of the unit).
        if not named or not re.search(named, question, re.IGNORECASE) or not re.search(named, row[3], re.IGNORECASE):
            continue
        if scope_version_ids is not None and row[2] not in scope_version_ids:
            continue
        with engine.connect() as conn:
            siblings = conn.execute(_UNIT_TABLE_CHUNKS_SQL, {"unit": row[1], "version": row[2]}).fetchall()
        wanted = [
            cid for cid, body in siblings
            if cid not in present and any(line.startswith("|") for line in body.split("\n"))
        ][:_MAX_TABLE_CHUNKS_PER_CAPTION]
        for cid in _filter_active_and_current(engine, wanted)[: _MAX_TABLE_CHUNKS_ADDED - added]:
            out.append(RankedChunk(chunk_id=cid, score=rc.score))
            present.add(cid)
            keep.update((cid, rc.chunk_id))
            added += 1
    if not added:
        return ranked
    while len(out) > top_k:  # the lowest-ranked other chunks make room
        drop = next((i for i in range(len(out) - 1, -1, -1) if out[i].chunk_id not in keep), None)
        if drop is None:
            break
        out.pop(drop)
    return out


_HEADING_ONLY_MAX_CHARS = 240
_HEADING_BODIES_PER_HEADING = 2
_HEADING_BODIES_TOTAL = 4
_HEADING_NAMES_TABLE = re.compile(
    r"\b(statements?|balance sheet|schedules?|tables?|exhibit|summary|breakdown|results of operations)\b", re.IGNORECASE
)
_HEADING_SIBLINGS_SQL = text(
    "SELECT chunks.id, chunks.ordinal, chunks.evidence_unit_id, chunks.evidence_version_id, chunks.text "
    "FROM chunks WHERE chunks.id IN :ids AND chunks.evidence_version_id IN :versions"
).bindparams(bindparam("ids", expanding=True), bindparam("versions", expanding=True))
_FOLLOWING_SQL = text(
    "SELECT id, ordinal, text FROM chunks WHERE evidence_unit_id = :unit AND evidence_version_id = :version "
    "AND ordinal > :ordinal ORDER BY ordinal"
)


def expand_heading_bodies(
    engine: Engine,
    ranked: list[RankedChunk],
    top_k: int,
    scope_version_ids: list[str] | None = None,
    audit: dict | None = None,
) -> list[RankedChunk]:
    """Bring in the table body of a retrieved statement/table heading (flag `table_heading_body_expansion`).

    A chunk that is only a heading (short, no table rows, names a statement / table / schedule) matches question
    words such as "fiscal year ended June 30" while the table chunks that follow it (same evidence unit) carry the
    numbers but none of the heading's words. For every such heading chunk the next table chunk(s) of the SAME unit
    and version are added right after it (at most `_HEADING_BODIES_PER_HEADING` per heading, `_HEADING_BODIES_TOTAL`
    in all; bodies already retrieved count toward the per-heading limit) and the list is cut back to `top_k` from the
    tail, never dropping a heading or an added body. Only chunks of versions that are ready, active and inside
    `scope_version_ids` are used; ids are unchanged. `audit` receives {heading_chunk_id: [added ids]}.
    """
    scope_version_ids = restrict_versions(scope_version_ids)
    if not ranked or engine is None:
        return ranked
    with engine.connect() as conn:
        versions = set(_eligible_version_ids(engine))
        if scope_version_ids is not None:
            versions.intersection_update(scope_version_ids)
        if not versions:
            return ranked
        rows = conn.execute(_HEADING_SIBLINGS_SQL, {"ids": [rc.chunk_id for rc in ranked], "versions": sorted(versions)}).fetchall()
    info = {r[0]: r for r in rows}
    present = {rc.chunk_id for rc in ranked}
    out: list[RankedChunk] = []
    keep: set[str] = set()
    added = 0
    for rc in ranked:
        out.append(rc)
        row = info.get(rc.chunk_id)
        if row is None or added >= _HEADING_BODIES_TOTAL or row[3] not in versions:
            continue
        body = row[4] or ""
        if len(body) > _HEADING_ONLY_MAX_CHARS or any(line.startswith("|") for line in body.split("\n")):
            continue
        if not _HEADING_NAMES_TABLE.search(body):
            continue
        with engine.connect() as conn:
            following = conn.execute(_FOLLOWING_SQL, {"unit": row[2], "version": row[3], "ordinal": row[1]}).fetchall()
        tables: list[str] = []
        for cid, _ordinal, ctext in following:
            if any(line.startswith("|") for line in (ctext or "").split("\n")):
                tables.append(cid)
                if len(tables) >= _HEADING_BODIES_PER_HEADING:
                    break
            elif tables:
                break
        wanted = [cid for cid in tables if cid not in present]
        for cid in _filter_active_and_current(engine, wanted)[: _HEADING_BODIES_TOTAL - added]:
            out.append(RankedChunk(chunk_id=cid, score=rc.score))
            present.add(cid)
            keep.update((cid, rc.chunk_id))
            added += 1
            if audit is not None:
                audit.setdefault(rc.chunk_id, []).append(cid)
    if not added:
        return ranked
    while len(out) > top_k:
        drop = next((i for i in range(len(out) - 1, -1, -1) if out[i].chunk_id not in keep), None)
        if drop is None:
            break
        out.pop(drop)
    return out


# ---------------------------------------------------------------- explicit table identity (flag explicit_source_resolution)

_TABLE_REF = re.compile(
    r"(?<![\w-])(Table|Schedule|Exhibit)\s+((?:[IVXLC]+|[A-Z]|\d+)(?:[-.][A-Za-z0-9]+)*)(?![\w-])", re.IGNORECASE
)
_TABLE_BUDGET = 8  # chunks added for all named tables together
_TABLE_BODY_CHUNKS = 3
_QUERY_WORD = re.compile(r"[a-z][a-z0-9]{3,}")
_QUERY_STOP = {"what", "which", "when", "does", "were", "that", "this", "with", "from", "according", "table", "many",
               "much", "have", "there", "their", "about", "would", "report", "reported"}
_UNITS_NAMING_SQL = text(
    "SELECT evidence_units.id, evidence_units.evidence_version_id, evidence_units.heading, evidence_units.locator_json "
    "FROM evidence_units WHERE evidence_version_id IN :versions AND (evidence_units.locator_json LIKE :like OR evidence_units.heading LIKE :like)"
).bindparams(bindparam("versions", expanding=True))
_VERSION_IDENTITY_SQL = text(
    "SELECT id, content_hash, file_path FROM evidence_versions WHERE id IN :ids"
).bindparams(bindparam("ids", expanding=True))
_UNIT_CHUNKS_SQL = text(
    "SELECT id, ordinal, text FROM chunks WHERE evidence_unit_id = :unit AND evidence_version_id = :version ORDER BY ordinal"
)


def _caption_strings(heading: str | None, locator_json: str | None) -> list[str]:
    out = [heading] if heading else []
    try:
        loc = json.loads(locator_json or "{}")
    except ValueError:
        return out
    for key in ("context", "heading_path"):
        out.extend(str(x) for x in (loc.get(key) or []))
    return out


def named_tables(question: str) -> list[tuple[str, str]]:
    """(kind, identifier) of every table the question names by its printed identifier ("Table I-A"), in order, once each."""
    seen: dict[tuple[str, str], None] = {}
    for m in _TABLE_REF.finditer(question):
        ident = m.group(2)
        if len(ident) == 1 and ident.islower():  # "table a" in prose
            continue
        seen.setdefault((m.group(1).title(), ident.upper()), None)
    return list(seen)


def resolve_explicit_tables(
    engine: Engine,
    ranked: list[RankedChunk],
    question: str,
    top_k: int,
    scope_version_ids: list[str] | None = None,
    trace: dict | None = None,
) -> list[RankedChunk]:
    """Hold a question that names a table to that table (flag `explicit_source_resolution`).

    Each named table ("Table I-A") is looked up among the evidence units of the versions the question may search
    (active source, ready version, inside `scope_version_ids`): a unit carries it when its stored caption context,
    heading or heading path starts "Table <id>". Outcomes, recorded in `trace`:

    * resolved: exactly one document has such a unit. The unit's caption chunk, its table-row chunks (the
      `_TABLE_BODY_CHUNKS` that share most words with the question) and its footnote are put first in the result,
      whether or not the caption was retrieved. They are chunks of the same version and keep their own ids, so scope
      and citations are unchanged; the lowest-ranked other chunks make room.
    * ambiguous: the identifier names units in more than one document. Nothing is added and nothing is picked.
    * unresolved: no unit carries it (the table may be unlabelled, in another form, or not exist). Nothing is
      added; this is NOT evidence that the table does not exist.

    Identifiers are compared whole, so "I-A" never matches "II-A". With no table named the input list is returned
    unchanged."""
    from docket.knowledge.documents.identity import canonical_key  # lazy: services import this module

    scope_version_ids = restrict_versions(scope_version_ids)
    refs = named_tables(question)
    if trace is not None:
        trace.clear()
    if not refs or engine is None:
        return ranked
    with engine.connect() as conn:
        eligible = {r[0] for r in conn.execute(_ELIGIBLE_VERSION_IDS_SQL, {
            "active_status": SourceStatus.ACTIVE.name, "ready_status": VersionStatus.READY.name})}
    if scope_version_ids is not None:
        eligible &= set(scope_version_ids)
    per_table = max(2, _TABLE_BUDGET // len(refs))
    words = {w for w in _QUERY_WORD.findall(question.lower()) if w not in _QUERY_STOP}
    front: list[str] = []
    for kind, ident in refs:
        pattern = re.compile(rf"^\W*{kind}\s+{re.escape(ident)}(?![\w-])", re.IGNORECASE)
        printed = re.compile(rf"(?<![\w-]){kind}\s+{re.escape(ident)}(?![\w-])", re.IGNORECASE)
        with engine.connect() as conn:
            units = conn.execute(_UNITS_NAMING_SQL, {"like": f"%{ident}%", "versions": sorted(eligible)}).fetchall()
        hits = [u for u in units if u[1] in eligible and any(pattern.match(s) for s in _caption_strings(u[2], u[3]))]
        label = f"{kind} {ident}"
        if not hits:
            if trace is not None:
                trace[label] = {"status": "unresolved"}
            continue
        # Byte-identical copies of one file are one document (the canonical copy is searched, as in E1);
        # different content is a different document.
        with engine.connect() as conn:
            info = {
                r[0]: (r[1], r[2]) for r in conn.execute(
                    _VERSION_IDENTITY_SQL, {"ids": sorted({u[1] for u in hits})})
            }
        documents = {info[v][0] for v in {u[1] for u in hits} if v in info}
        if len(documents) != 1:
            if trace is not None:
                trace[label] = {"status": "ambiguous", "documents": len(documents)}
            continue
        canonical = min((v for v in {u[1] for u in hits} if v in info), key=lambda v: canonical_key(info[v][1], v))
        hits = [u for u in hits if u[1] == canonical]
        picked: list[str] = []
        for unit_id, version_id, _h, _l in hits:
            with engine.connect() as conn:
                chunks = conn.execute(_UNIT_CHUNKS_SQL, {"unit": unit_id, "version": version_id}).fetchall()
            has_rows = [any(line.startswith("|") for line in body.split("\n")) for _i, _o, body in chunks]
            body_ids = sorted(
                (i for (i, _o, body), rows in zip(chunks, has_rows) if rows),
                key=lambda i: (-sum(w in next(b for c, _o, b in chunks if c == i).lower() for w in words),
                               next(o for c, o, _b in chunks if c == i)),
            )[:_TABLE_BODY_CHUNKS]
            caption = next((i for (i, _o, body), rows in zip(chunks, has_rows)
                            if not rows and printed.search(body)), None)
            last_body = max((n for n, rows in enumerate(has_rows) if rows), default=None)
            foot = None
            if last_body is not None and last_body + 1 < len(chunks) and not has_rows[last_body + 1]:
                foot = chunks[last_body + 1][0]
            order = {c[0]: n for n, c in enumerate(chunks)}
            picked += sorted([x for x in (caption, *body_ids, foot) if x], key=order.__getitem__)
        picked = list(dict.fromkeys(_filter_active_and_current(engine, picked)))[:per_table]
        front.extend(picked)
        if trace is not None:
            trace[label] = {"status": "resolved", "chunks": len(picked)}
    front = list(dict.fromkeys(front))
    if not front:
        return ranked
    top_score = ranked[0].score if ranked else 1.0
    head = [RankedChunk(chunk_id=c, score=top_score) for c in front]
    rest = [rc for rc in ranked if rc.chunk_id not in set(front)]
    return (head + rest)[: max(top_k, len(head))]
