"""E5 unified answering engine: a thin, deterministic orchestration layer (experimental, default off).

It adds no retrieval or answering machinery of its own. For one question it only decides WHICH of the existing
capabilities run, from signals that are already computed without a model call, and checks that the evidence the
answer will rest on covers what the question names:

* ``text``            the ordinary hybrid retrieval path (default, and the fallback for anything uncertain);
* ``identity``        E1 identity-first retrieval, when the question names one document;
* ``structured``      E2 whole-clause or table-row evidence, when a stored structure record exists for the one
                      document the question is about;
* ``table``           E3 deterministic CSV/XLSX/PDF-table operations, when in-scope sources hold tables and the
                      question states a table operation (E3 keeps all of its own refusals);
* ``multi_document``  two or more named documents: each one's evidence is required and reported separately.

Nothing here widens scope: every identifier it handles comes from the question's own authorized scope, and the
decision is recorded in ``QueryResult.unified``. See `QueryService._unified_plan` for the wiring.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Iterable
from contextvars import ContextVar
from dataclasses import dataclass, field
from pathlib import PurePath
from typing import Any

ROUTE_TEXT = "text"
ROUTE_IDENTITY = "identity"
ROUTE_STRUCTURED = "structured"
ROUTE_TABLE = "table"
ROUTE_MULTI = "multi_document"
ROUTES = (ROUTE_TEXT, ROUTE_IDENTITY, ROUTE_STRUCTURED, ROUTE_TABLE, ROUTE_MULTI)

# Set per question by `QueryService.ask`: identity-first retrieval is on for THIS question only (the setting itself
# is never touched). Always assigned at the start of `ask`, so it cannot leak between questions.
FORCE_IDENTITY: ContextVar[bool] = ContextVar("docket_unified_force_identity", default=False)

TABULAR_SUFFIXES = (".csv", ".xlsx", ".xlsm", ".xls", ".tsv")
# A document with more tables than this many in-scope candidates is not inspected for table structure.
MAX_INSPECTED_DOCUMENTS = 5
MAX_STRUCTURED_PASSAGES = 8

_OPERATION_RE = re.compile(
    r"\b(total|totals|sum|average|mean|median|how many|highest|lowest|largest|smallest|maximum|"
    r"minimum|difference|list (?:the|all)|(?:under|over|above|below)\s+[\d$€£])",
    re.IGNORECASE,
)
_TABLE_WORD_RE = re.compile(
    r"\b(table|schedule|row|column|spreadsheet|worksheet|sheet|percentage|percent|rate|royalty|fee|price|"
    r"severity|page)\b",
    re.IGNORECASE,
)
# Spreadsheet recovery: a question that names tabular data by its kind ("the population CSV", "the housing workbook",
# "the earthquake catalogue").
_TABULAR_NOUN_RE = re.compile(
    r"\b(?:csv|tsv|xlsx|xls|spreadsheet|workbook|worksheet|catalogue|catalog|data ?set)\b", re.IGNORECASE
)
_GENERIC_NAME_WORDS = frozenset(
    "data dataset datasets csv tsv xlsx xls file files table tables sheet sheets the and new all".split()
)
_MAX_HINTS = 3
# An identifier that carries a digit: "SO-4037", "E-017", "SKU-708", "FV-4020".
_ID_RE = re.compile(r"\b[A-Za-z]{1,6}[-_/][A-Za-z0-9]*\d[A-Za-z0-9]*\b")
_CLAUSE_RE = re.compile(
    r"\b(?:section|sec\.|clause|article|paragraph|§)\s*(\d+(?:\.\d+){0,4})(?![\d])", re.IGNORECASE
)
_QUOTED_RE = re.compile(r"[\"“]([^\"”]{4,60})[\"”]")


# A dependent extremum: "the sales of the store WITH THE weakest growth", "the manager of the region that has the highest
# turnover": a row is picked by a superlative of one column and another column of it is asked for. Only a routing signal
# (the route also needs in-scope tabular evidence, and the planner and validators still decide).
_DEPENDENT_EXTREMUM_RE = re.compile(
    r"\b(?:with|has|had|having|have|that (?:has|had|have)|where)\s+the\s+(?:[\w-]+\s+){0,3}?"
    r"(?:highest|lowest|largest|smallest|greatest|biggest|weakest|strongest|worst|best|fewest|least|most|poorest|slowest|fastest)\b",
    re.IGNORECASE,
)


def table_intent(question: str) -> bool:
    """True when the question states an operation over table values or names a row identifier."""
    return bool(_OPERATION_RE.search(question) or _ID_RE.search(question) or _DEPENDENT_EXTREMUM_RE.search(question))


# "What did <a stored row> cost in September?" asks for an amount without naming an operation: the amount nouns/verbs below
# make it a quantity question (still routed to the tables only when a stored table holds an entity the question names).
_QUANTITY_RE = re.compile(
    r"\bhow much\b|\bthe (?:most|least|fewest|greatest|largest|smallest)\b"
    r"|\bwhat\s+(?:was|were|is|are|did|does|do|will)\b[^?]{0,90}?\b(?:cost|costs|spen[dt]|spending|expenditure|revenue|income|budget(?:ed)?|earn(?:ed|ings)?|price|fees?)\b",
    re.IGNORECASE)
_MAX_EVIDENCE_CELLS = 20000
_GENERIC_HEADINGS = frozenset({"total", "amount", "value", "number", "count", "names", "period", "category", "description", "column"})


def quantity_intent(question: str) -> bool:
    """An amount is asked for in words that name no operation ("how much energy ..."). It is only a signal: the route also
    needs the stored tables to hold something the question names (`names_stored_entity`)."""
    return bool(_QUANTITY_RE.search(question))


def revision_intent(question: str) -> bool:
    """INT-06: the question asks for a figure as revised or as originally printed ("the revised budget", "the originally
    approved fee", "after the venue increase"). Only a signal: the route also needs a stored table to hold something the
    question names, and the table path (not the prose path) is where a stated update to a table value is applied."""
    from docket.intelligence.tables.adjust import select_as_of

    return select_as_of(question) is not None


def names_stored_entity(question: str, records: Iterable[dict]) -> bool:
    """True when a text cell of one of these stored tables (a site, region, ward, item) is printed in the question as a whole
    phrase. Library reads only, no model; a question about a contract or policy names none and stays on the text route."""
    from docket.intelligence.tables.units import cell_text, fold

    asked, seen = fold(question), 0
    for record in records:
        for table in (record or {}).get("tables", []):
            for row in table.get("rows", []):
                for cell in row.get("cells", []):
                    seen += 1
                    if seen > _MAX_EVIDENCE_CELLS:
                        return False
                    text = fold(cell_text(cell))
                    if len(text) >= 4 and re.search(r"[a-z]", text) and re.search(rf"(?<![a-z0-9]){re.escape(text)}(?![a-z0-9])", asked):
                        return True
            # or the question uses a measure the table names in a column heading ("energy" for Energy_MWh)
            words = set(re.findall(r"[a-z]{5,}", asked))
            for column in table.get("columns", []):
                heading = set(re.findall(r"[a-z]{5,}", fold(column.get("name") or "").replace("_", " "))) - _GENERIC_HEADINGS
                if heading & words:
                    return True
    return False


_COMPUTED_RE = re.compile(
    r"\b(?:total|totals|sum|combined|altogether|average|mean|difference|net|after|before|increase[ds]?|decrease[ds]?|"
    r"change[ds]?|updated?|revised|adjusted|plus|minus|less|more than)\b", re.IGNORECASE)


def asks_for_computed_figure(question: str) -> bool:
    """The answer is a figure built from several stored values or from a value and a later change to it. Prose alone
    cannot be taken to hold it, so a refused table operation never turns into a prose answer for such a question."""
    return bool(_COMPUTED_RE.search(question))


def table_words(question: str) -> bool:
    return bool(_TABLE_WORD_RE.search(question))


def clause_numbers(question: str) -> list[str]:
    """Clause or section numbers the question refers to by number ("Section 2.5"), in order, without duplicates."""
    return list(dict.fromkeys(m.group(1) for m in _CLAUSE_RE.finditer(question)))


_CLAUSE_OF_RE = re.compile(
    r"\b(?:section|clause|article|paragraph)\s+\d+(?:\.\d+)*(?:\s*\([a-z0-9]+\))*\s+(?:of|in)\s+(?:the\s+)?", re.IGNORECASE
)


def without_clause_refs(question: str) -> str:
    """The question with "Section 2.1 of the" removed, for document-name resolution only: a leading capitalised
    "Section ... of the Services Agreement" would otherwise read as one long document name."""
    return _CLAUSE_OF_RE.sub("the ", question)


def clause_titles(question: str) -> list[str]:
    """Quoted clause headings ("Non-Compete Covenant"). A quoted file name is not a heading."""
    return [
        t.strip() for t in _QUOTED_RE.findall(question)
        if not t.strip().lower().endswith((".pdf", ".docx", ".csv", ".xlsx", ".txt"))
    ]


def row_identifiers(question: str) -> list[str]:
    return list(dict.fromkeys(_ID_RE.findall(question)))


def tabular_noun(question: str) -> bool:
    return bool(_TABULAR_NOUN_RE.search(question))


def tabular_name_hints(question: str, files: dict[str, str]) -> tuple[str, ...]:
    """Versions of tabular files whose name words appear in the question ("population" for
    ``datahub_population.csv``): the files sharing the largest number of words with it, at most three, none
    when no file shares a word. Words are the alphabetic parts of the file name; generic words ("data", "csv")
    count for nothing. A hint only offers the file's tables to the table planner, which still has to name the
    table and pass every check."""
    asked = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", question)}
    asked |= {w[:-1] for w in asked if w.endswith("s")}
    scores: dict[str, int] = {}
    for version, path in files.items():
        words = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", PurePath(path).stem)} - _GENERIC_NAME_WORDS
        hits = len(words & asked)
        if hits:
            scores[version] = hits
    if not scores:
        return ()
    top = max(scores.values())
    found = sorted(v for v, n in scores.items() if n == top)
    return tuple(found[:_MAX_HINTS]) if len(found) <= _MAX_HINTS else ()


_RARE_DF = 3  # a file-name word that occurs in at most this many eligible file names is distinctive
_MAX_SOURCE_HINTS = 4


def source_name_hints(question: str, candidates: dict[str, str], everyone: dict[str, str]) -> tuple[str, ...]:
    """Versions among `candidates` that the question names by distinctive words of their file names ("NOAA" for
    ``noaa_ncei_global_land_ocean_temperature_departures.csv``; "Monthly Treasury Statement"). A file qualifies with one
    word that no other eligible file name has, or two words that at most `_RARE_DF` eligible names have. This only
    offers the file's tables to the table planner (which still has to name one and pass every check); several files
    may qualify, so a question about two sources offers both. `everyone` (the authorized versions) measures rarity."""
    def words_of(path: str) -> set[str]:
        return {w.lower() for w in re.findall(r"[A-Za-z]{3,}", PurePath(path).stem)} - _GENERIC_NAME_WORDS

    asked = {w.lower() for w in re.findall(r"[A-Za-z]{3,}", question)}
    asked |= {w[:-1] for w in asked if w.endswith("s")}
    frequency: dict[str, int] = {}
    for path in everyone.values():
        for word in words_of(path):
            frequency[word] = frequency.get(word, 0) + 1
    scored: list[tuple[int, str]] = []
    for version, path in candidates.items():
        hit = [w for w in words_of(path) if w in asked]
        unique = [w for w in hit if frequency.get(w, 0) <= 1]
        rare = [w for w in hit if frequency.get(w, 0) <= _RARE_DF]
        if unique or len(rare) >= 2:
            scored.append((-(len(unique) * 2 + len(rare)), version))
    return tuple(v for _, v in sorted(scored)[:_MAX_SOURCE_HINTS])


def is_tabular(path: str) -> bool:
    return PurePath(path).suffix.lower() in TABULAR_SUFFIXES


@dataclass(frozen=True)
class Requirement:
    """One thing the answer needs evidence for: a whole document, or a numbered clause inside one."""

    kind: str  # "document" | "clause"
    label: str  # a document name or "section 2.5": never more than the user typed
    versions: tuple[str, ...]  # the authorized versions that can satisfy it
    number: str | None = None


@dataclass(frozen=True)
class RoutePlan:
    route: str
    reason: str
    force_identity: bool = False
    force_fast: bool = False
    clauses: tuple[str, ...] = ()
    titles: tuple[str, ...] = ()
    identifiers: tuple[str, ...] = ()
    documents: tuple[tuple[str, ...], ...] = ()  # one tuple of versions per document the question is about
    names: tuple[str, ...] = ()
    scope_ids: tuple[str, ...] | None = None  # versions this question may search (None = every eligible one)
    notes: tuple[str, ...] = ()
    hints: tuple[str, ...] = ()  # tabular versions whose file-name words the question uses (spreadsheet recovery)
    resolution: tuple[dict[str, Any], ...] = ()  # date / identifier references and the documents they resolved to

    def record(self) -> dict[str, Any]:
        out: dict[str, Any] = {"route": self.route, "reason": self.reason}
        if self.notes:
            out["notes"] = list(self.notes)
        if self.hints:
            out["name_hints"] = list(self.hints)
        if self.resolution:
            out["resolved_references"] = [dict(r) for r in self.resolution]
        return out


def text_plan(reason: str, **kw: Any) -> RoutePlan:
    return RoutePlan(ROUTE_TEXT, reason, **kw)


def decide(
    question: str,
    *,
    named_gap: bool,
    outside_scope: bool,
    scope_ids: list[str] | None,
    named_groups: list[tuple[str, ...]],
    named_names: list[str],
    boundary_groups: list[tuple[str, ...]],
    resolve_identity: Callable[[], Any],
    eligible: dict[str, str],  # version id -> file path, every version this question may search
    has_structure: Callable[[str], bool],
    has_tables: Callable[[str], bool],
    spreadsheet_recovery: bool = False,
    source_hints: bool = False,
    quantity_evidence: Callable[[list[str]], bool] | None = None,
) -> RoutePlan:
    """The route for one question. Deterministic; conservative: whatever is not clearly one route is `text`.

    `named_groups` are the question's own named files (two or more form a comparison); `boundary_groups` are the
    documents the caller selected by hand; `resolve_identity` runs E1's name resolution (library lookup, no model).
    `eligible` holds only versions inside the authorized scope, so every later step stays inside it."""
    if named_gap or outside_scope:
        return text_plan("named source unavailable or outside scope: the ordinary path refuses it")
    searchable = scope_ids if scope_ids is not None else list(eligible)
    searchable = [v for v in searchable if v in eligible]
    scope = tuple(scope_ids) if scope_ids is not None else None
    clauses, titles, ids = tuple(clause_numbers(question)), tuple(clause_titles(question)), tuple(row_identifiers(question))

    groups: list[tuple[str, ...]] = [tuple(g) for g in named_groups if g]
    names = list(named_names)
    source = "named files"
    if len(groups) < 2 and len(boundary_groups) >= 2:
        groups, names, source = [tuple(g) for g in boundary_groups], [], "selected documents"
    identity = None
    if len(groups) < 2 and not named_groups and len(boundary_groups) < 2:
        identity = resolve_identity()
        if identity is not None and identity.status in ("ambiguous", "unknown"):
            # E1's own refusal (a document the question names is absent or ambiguous): never substituted.
            return RoutePlan(
                ROUTE_IDENTITY, f"identity {identity.status}: refused rather than answered from other documents",
                force_identity=True, force_fast=True, scope_ids=scope,
            )
        if identity is not None and identity.status == "resolved":
            groups, names, source = [tuple(g) for g in identity.groups], list(identity.file_names), "identity-first"

    if len(groups) >= 2:
        return RoutePlan(
            ROUTE_MULTI, f"{len(groups)} documents named ({source}): separate evidence for each",
            force_identity=identity is not None, force_fast=True, documents=tuple(groups), names=tuple(names),
            scope_ids=scope, clauses=clauses,
        )

    in_scope = [v for g in groups for v in g] or searchable
    one_document = len(groups) == 1 or (len(boundary_groups) == 1 and not named_groups)
    if len(groups) == 1:
        in_scope = list(groups[0])
    elif len(boundary_groups) == 1:
        in_scope = [v for v in boundary_groups[0] if v in eligible] or in_scope
        groups = [tuple(in_scope)]
        one_document = True

    # E3: deterministic table operations.
    if in_scope:
        tabular = [v for v in in_scope if is_tabular(eligible.get(v, "")) and has_structure(v)]
        others = [v for v in in_scope if v not in tabular]
        pdf_tables = False
        if one_document or len(others) <= MAX_INSPECTED_DOCUMENTS and len(in_scope) <= MAX_INSPECTED_DOCUMENTS:
            pdf_tables = any(has_tables(v) for v in others if has_structure(v))
        hints: tuple[str, ...] = ()
        if spreadsheet_recovery and tabular and not one_document and not names:
            hints = tabular_name_hints(question, {v: eligible[v] for v in tabular})
        recovered = bool(tabular) and spreadsheet_recovery and (bool(hints) or tabular_noun(question))
        if source_hints and not one_document and not names:
            held = [v for v in in_scope if v in tabular or (v in others and has_structure(v) and has_tables(v))]
            more = source_name_hints(question, {v: eligible[v] for v in held}, eligible)
            hints = tuple(dict.fromkeys([*hints, *more]))[:_MAX_SOURCE_HINTS]
            recovered = recovered or bool(more)
        # "How much energy did <a stored site> generate ...": an amount asked for without an operation word, routed to the
        # tables only when a stored table holds an entity the question names (never on the words alone).
        quantity = (
            quantity_evidence is not None and quantity_intent(question)
            and quantity_evidence([v for v in in_scope if v in tabular or (v in others and has_structure(v) and has_tables(v))])
        )
        # A revised or original figure of a stored table row ("the revised budget for <a stored row>"): its update is applied
        # by the table path; the prose path would let a model compute it, so the table path gets it when a row is named.
        revision = (
            quantity_evidence is not None and revision_intent(question)
            and quantity_evidence([v for v in in_scope if v in tabular or (v in others and has_structure(v) and has_tables(v))])
        )
        if (tabular or pdf_tables) and (
            table_intent(question) or (pdf_tables and table_words(question)) or (one_document and tabular)
            or recovered or quantity or revision
        ):
            return RoutePlan(
                ROUTE_TABLE, "table operation over in-scope tabular evidence", scope_ids=scope,
                documents=tuple(groups), names=tuple(names), identifiers=ids, hints=hints if (recovered or (source_hints and hints)) else (),
            )

    # E2: one document, a numbered or quoted clause, and a stored structure record.
    if one_document and (clauses or titles) and any(has_structure(v) for v in in_scope):
        return RoutePlan(
            ROUTE_STRUCTURED, "numbered or quoted clause in one document with structured evidence",
            force_identity=identity is not None, documents=tuple(groups), names=tuple(names), scope_ids=scope,
            clauses=clauses, titles=titles, force_fast=True,
        )

    # E1: the question identifies one document.
    if identity is not None and identity.status == "resolved":
        return RoutePlan(
            ROUTE_IDENTITY, "the question names one document", force_identity=True, force_fast=True,
            documents=tuple(groups), names=tuple(names), scope_ids=scope,
        )
    return text_plan("no document, clause or table signal", scope_ids=scope)


@dataclass
class Coverage:
    """Required evidence versus found, and whether the single targeted retry was spent."""

    required: list[dict[str, Any]] = field(default_factory=list)
    retry_used: bool = False
    retry_added: int = 0

    def record(self) -> dict[str, Any]:
        found = sum(1 for r in self.required if r["found"])
        return {
            "required": len(self.required), "found": found, "complete": found == len(self.required),
            "retry_used": self.retry_used, "retry_added_passages": self.retry_added, "items": self.required,
        }


def clause_in_text(number: str, text: str) -> bool:
    """Whether `text` carries the clause number as its own token ("2.5" but not "12.5" or "2.51")."""
    return re.search(rf"(?<![\w.]){re.escape(number)}(?![\w]|\.\d)", text) is not None


def requirements(plan: RoutePlan, names: Iterable[str] = ()) -> list[Requirement]:
    """What the plan says the evidence must contain. Documents the question names, and clause numbers it cites for a
    single document. Decomposition stops there: free-text sub-questions are never guessed."""
    out: list[Requirement] = []
    labels = list(names) or list(plan.names)
    if plan.route in (ROUTE_MULTI, ROUTE_IDENTITY, ROUTE_STRUCTURED):
        for index, group in enumerate(plan.documents):
            label = labels[index] if index < len(labels) else f"document {index + 1}"
            out.append(Requirement("document", label, tuple(group)))
    if plan.route == ROUTE_STRUCTURED and len(plan.documents) == 1:
        for number in plan.clauses:
            out.append(Requirement("clause", f"section {number}", tuple(plan.documents[0]), number))
    return out


def assess(reqs: list[Requirement], evidence: list[Any], coverage: Coverage | None = None) -> Coverage:
    """Mark each requirement found or missing in `evidence` (objects with `evidence_version_id`, `text`)."""
    coverage = coverage or Coverage()
    coverage.required = []
    for req in reqs:
        mine = [e for e in evidence if e.evidence_version_id in req.versions]
        if req.kind == "clause":
            hits = [e for e in mine if clause_in_text(req.number or "", e.text)]
        else:
            hits = mine
        coverage.required.append({"kind": req.kind, "label": req.label, "evidence": len(hits), "found": bool(hits)})
    return coverage


def missing(coverage: Coverage) -> list[int]:
    return [i for i, r in enumerate(coverage.required) if not r["found"]]


# E3 operations that only read rows back; arithmetic over an ambiguous column is never softened.
_READ_ONLY_OPERATIONS = frozenset({"lookup", "filter"})


def soft_header_refusal(outcome: Any, unified_route: bool) -> bool:
    """True when an E3 limitation may be handed to the ordinary text path instead of being final.

    Only one case qualifies: ``ambiguous_column`` (two columns with the same heading) on a table that came from a
    PDF (the repeated heading is a layout artefact, not data) for a read-back operation (lookup / filter). Every other
    limitation (damaged or missing values, ambiguous rows or tables, units, incomplete or unverified data, summary
    rows, size) stays a terminal refusal, as does any arithmetic over a duplicated heading and any CSV/XLSX table."""
    if not unified_route or getattr(outcome, "status", None) != "limitation":
        return False
    record = outcome.record or {}
    if (record.get("refusal") or {}).get("code") != "ambiguous_column":
        return False
    if (record.get("plan") or {}).get("operation") not in _READ_ONLY_OPERATIONS:
        return False
    document = getattr(outcome, "document", None)
    return bool(document) and not is_tabular(document)
