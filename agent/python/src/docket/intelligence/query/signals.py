"""Deterministic query signals (Upgrade doc 05 section 6): explicit file
scoping, "does the question state a period", and ambiguous-period detection.

No model calls. The decision recorded in doc 05 is "scope retrieval on explicit
names, boost the rest, and ask when ambiguous": a file is scoped ONLY when the
question explicitly names it (see `_explicit_matches`); topical words that merely
resemble a file name never scope (they stay ranking boosts through the indexed
text). Periods are soft signals: a question that states a fiscal year, a year or
a quarter is not treated as ambiguous; a bare month name is not a period.

Ambiguity (`detect_period_ambiguity`) is decided AFTER retrieval, from the chunks
that will actually be shown to the model.

Known gap (deliberately out of scope here): actual vs budget WITHIN the same
fiscal year (`Revenue-FY2025-26` vs `Revenue-FY2025-26-Budget`) is a different
ambiguity that this module does not detect: both workbooks carry the same
fiscal-year label, so `detect_period_ambiguity` treats them as one period.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from functools import lru_cache
from pathlib import Path
from typing import Sequence

from sqlalchemy import Engine, text

from docket.core.db.models import SourceStatus, VersionStatus
from docket.documents.parsing.xlsx_context import _FY, fiscal_year_items
from docket.knowledge.retrieval.hybrid import number_forms
from docket.knowledge.retrieval.resolver import ResolvedEvidence

# A scoping stem needs at least this many tokens ("budget.xlsx" never scopes).
MIN_STEM_TOKENS = 2

_FILE_NOUNS = (
    "file", "workbook", "spreadsheet", "sheet", "deck", "presentation", "memo",
    "document", "doc", "xlsx", "pptx", "docx",
)
_SEPARATORS = r"[-_.\s]+"
_QUOTE_OPEN = "\"'`“‘"
_QUOTE_CLOSE = "\"'`”’"
# A stem must not be a fragment of a longer name: not preceded or followed by an
# alphanumeric, nor by `-`/`_`/`.` + word character (so `Revenue-FY2025-26` does
# not match inside `Revenue-FY2025-26-Budget`).
_STEM_LEFT = r"(?<![A-Za-z0-9])(?<![-_.]\w)"
_STEM_RIGHT = r"(?![A-Za-z0-9])(?![-_.]\w)"

_YEAR_RE = re.compile(r"(?<!\d)(?:19|20)\d{2}(?!\d)")
_PERIOD_RE = re.compile(r"(?<![A-Za-z0-9])(?:Q[1-4]|H[12])(?![A-Za-z0-9])", re.IGNORECASE)
_NOISE_CONTEXT_RE = re.compile(r"^(?:fiscal year \d{4} \d{2,4}|FY\s?\d{2,4}\s?[-–/]\s?\d{2,4})$", re.IGNORECASE)
_MAX_NOTE_CONTEXT_LINES = 3


@dataclass(frozen=True)
class EligibleFile:
    """A READY version of an ACTIVE source, by its file name."""

    name: str  # basename, e.g. "Revenue-FY2025-26.xlsx"
    version_id: str

    @property
    def stem(self) -> str:
        return Path(self.name).stem

    @property
    def suffix(self) -> str:
        return Path(self.name).suffix


@dataclass(frozen=True)
class QuerySignals:
    scope_version_ids: list[str] = field(default_factory=list)
    scope_files: list[str] = field(default_factory=list)  # human description of the scope
    has_period: bool = False
    number_forms: list[str] = field(default_factory=list)
    # M-B2 source completeness (filled by the service; defaults keep every other caller unchanged).
    named_gap: bool = False   # the question explicitly names a file that cannot be part of the answer
    named_groups: tuple[tuple[str, ...], ...] = ()  # version ids of each AVAILABLE explicitly named file
    # M-B3 complete source set: the groups that DEFINE the scope (the question's own named files, else the follow-up
    # rewrite's); two or more means the scope is their union and each one must be represented in the evidence.
    named_scope: tuple[tuple[str, ...], ...] = ()
    # M-B3: a named file name carried by distinct sources with DIFFERENT content: (variant version ids, ...) per
    # such name. Byte-identical copies form one variant. The service refuses when the boundary cannot pick one.
    named_variants: tuple[tuple[tuple[str, ...], ...], ...] = ()

    @property
    def scoped(self) -> bool:
        return bool(self.scope_version_ids)


_ELIGIBLE_FILES_SQL = text(
    "SELECT evidence_versions.id, evidence_versions.file_path, sources.path, sources.id "
    "FROM evidence_versions JOIN sources ON sources.id = evidence_versions.source_id "
    "WHERE sources.status = :active_status "
    "AND evidence_versions.status IN (:ready_status, :text_ready_status) "
    "ORDER BY evidence_versions.id"
)


@dataclass(frozen=True)
class EligibleVersion:
    """One eligible version with where it lives: `path` is the version's own
    file, else the source path (the same fallback the resolver uses)."""

    version_id: str
    path: str
    source_id: str


def load_eligible_versions(engine: Engine) -> list[EligibleVersion]:
    """READY versions of ACTIVE sources (revoked and non-READY files are never
    candidates). The single eligibility query: `load_eligible_files` and the
    query scope (`docket.intelligence.query.scope`) both read it."""
    with engine.connect() as conn:
        rows = conn.execute(
            _ELIGIBLE_FILES_SQL,
            {
                "active_status": SourceStatus.ACTIVE.name,
                "ready_status": VersionStatus.READY.name,
                # Keyword-only (TEXT_READY) files are nameable and scopeable;
                # the vector leg still serves READY versions only.
                "text_ready_status": VersionStatus.TEXT_READY.name,
            },
        ).all()
    return [EligibleVersion(vid, fp or sp, source_id) for vid, fp, sp, source_id in rows]


def load_eligible_files(engine: Engine) -> list[EligibleFile]:
    """READY versions of ACTIVE sources (revoked and non-READY files are never
    candidates), named like the resolver names them: the version's own file,
    else the source path."""
    return [
        EligibleFile(name=Path(v.path).name, version_id=v.version_id)
        for v in load_eligible_versions(engine)
    ]


_INELIGIBLE_NAMES_SQL = text(
    "SELECT DISTINCT COALESCE(evidence_versions.file_path, sources.path) "
    "FROM evidence_versions JOIN sources ON sources.id = evidence_versions.source_id "
    "WHERE NOT (sources.status = :active_status AND evidence_versions.status IN (:ready_status, :text_ready_status))"
)


def load_ineligible_names(engine: Engine) -> list[str]:
    """File names of versions that can NOT be searched (revoked or removed source, superseded, pending or failed
    version). Used only to recognise that a question names a file that is not available (M-B2); never a candidate."""
    with engine.connect() as conn:
        rows = conn.execute(
            _INELIGIBLE_NAMES_SQL,
            {
                "active_status": SourceStatus.ACTIVE.name,
                "ready_status": VersionStatus.READY.name,
                "text_ready_status": VersionStatus.TEXT_READY.name,
            },
        ).all()
    return [Path(p).name for (p,) in rows if p]


@lru_cache(maxsize=65536)
def _stem_tokens_cached(stem: str) -> tuple[str, ...]:
    return tuple(t for t in re.split(_SEPARATORS, stem.lower()) if t)


def load_version_identity(engine: Engine, version_ids: Sequence[str]) -> dict[str, tuple[str, str]]:
    """`{version id: (source id, content hash)}` for the given versions (one bounded query; used only for a file
    name that more than one eligible version carries, to tell re-ingested/byte-identical copies from genuinely
    different files that share a name)."""
    ids = sorted(set(version_ids))
    out: dict[str, tuple[str, str]] = {}
    for i in range(0, len(ids), 400):
        part = ids[i:i + 400]
        ph = ",".join(f":v{j}" for j in range(len(part)))
        with engine.connect() as conn:
            rows = conn.execute(
                text(f"SELECT id, source_id, content_hash FROM evidence_versions WHERE id IN ({ph})"),
                {f"v{j}": v for j, v in enumerate(part)},
            ).all()
        out.update({vid: (sid, ch or vid) for vid, sid, ch in rows})
    return out


def _stem_tokens(stem: str) -> list[str]:
    return list(_stem_tokens_cached(stem))


@lru_cache(maxsize=65536)
def _name_tokens(name: str) -> tuple[str, ...]:
    """Stem tokens of a file name (cached: the same names are scanned for every question)."""
    return _stem_tokens_cached(Path(name).stem)


def _stem_pattern(tokens: Sequence[str]) -> str:
    return _SEPARATORS.join(re.escape(t) for t in tokens)


def _explicit_matches(question: str, name: str) -> tuple[int, int] | None:
    """Span of the best EXPLICIT reference to file `name` in `question`, or
    None. Explicit means one of: the full file name with its extension; the full
    stem inside quotes/backticks; the full stem adjacent (at most one word away)
    to a file-type noun. Separators `- _ .` and space are interchangeable
    inside the stem; case is ignored."""
    stem, suffix = Path(name).stem, Path(name).suffix
    tokens = _stem_tokens(stem)
    if len(tokens) < MIN_STEM_TOKENS:
        return None
    pattern = _stem_pattern(tokens)
    flags = re.IGNORECASE

    if suffix:
        m = re.search(
            rf"(?<![A-Za-z0-9_-]){pattern}{re.escape(suffix)}(?![A-Za-z0-9])", question, flags
        )
        if m:
            return m.span()
    m = re.search(rf"[{_QUOTE_OPEN}]\s*{pattern}\s*[{_QUOTE_CLOSE}]", question, flags)
    if m:
        return m.span()
    nouns = "|".join(_FILE_NOUNS)
    for rx in (
        rf"(?<![A-Za-z0-9])(?:{nouns})s?\s+(?:\w+\s+)?{_STEM_LEFT}{pattern}{_STEM_RIGHT}",
        rf"{_STEM_LEFT}{pattern}{_STEM_RIGHT}\s+(?:\w+\s+)?(?:{nouns})s?(?![A-Za-z0-9])",
    ):
        m = re.search(rx, question, flags)
        if m:
            return m.span()
    return None


def has_period(question: str) -> bool:
    """True when the question states a period: a fiscal-year label, a four-digit
    year or year range, or Q1-Q4/H1/H2. A bare month name is NOT a period."""
    return bool(fiscal_year_items(question) or _YEAR_RE.search(question) or _PERIOD_RE.search(question))


def verbatim_name_span(question: str, file_name: str) -> tuple[int, int] | None:
    """Span of the VERBATIM full file name (with its extension) in `question`: case-insensitive, at non-alphanumeric
    boundaries (a name preceded by `[A-Za-z0-9_-]` or followed by `[A-Za-z0-9]` is a fragment of a longer name).
    Works for names with commas, parentheses and trailing dots. Plain substring search: no per-name regex compile."""
    name = (file_name or "").strip()
    if not name or "." not in name:
        return None
    ql, nl = question.lower(), name.lower()
    if len(ql) != len(question):                      # exotic case folding changed the length: positions unreliable
        return None
    start = 0
    while True:
        i = ql.find(nl, start)
        if i < 0:
            return None
        j = i + len(nl)
        left_ok = i == 0 or not (ql[i - 1] in "_-" or (ql[i - 1].isascii() and ql[i - 1].isalnum()))
        right_ok = j == len(ql) or not (ql[j].isascii() and ql[j].isalnum())
        if left_ok and right_ok:
            return i, j
        start = i + 1


def extract_signals(
    question: str, eligible_files: Sequence[EligibleFile], *, verbatim_names: bool = False,
    exact_short_names: bool = False,
) -> QuerySignals:
    """All deterministic signals for `question` against the eligible files.

    Scope rule: collect every file with an explicit reference; drop a candidate
    whose matched text lies inside a longer candidate's (the longest stem wins);
    if exactly one file name remains (a name held by several versions scopes to
    all of them) scope to it, otherwise do NOT scope (several files named, or a
    tie): never guess."""
    spans: dict[str, tuple[int, int]] = {}
    versions: dict[str, list[str]] = {}
    display: dict[str, str] = {}
    for f in eligible_files:
        key = f.name.lower()
        versions.setdefault(key, []).append(f.version_id)
        display.setdefault(key, f.name)
        if key not in spans:
            span = _explicit_matches(question, f.name)
            if span is not None:
                spans[key] = span

    def contained(a: tuple[int, int], b: tuple[int, int]) -> bool:
        return b[0] <= a[0] and a[1] <= b[1] and a != b

    if (not spans and verbatim_names) or exact_short_names:
        # E1b (M-B1, opt-in): the stem rules found nothing; accept the VERBATIM full file name with its
        # extension (commas, parentheses and trailing dots included) at non-alphanumeric boundaries.
        for key, name in display.items():
            if len(_stem_tokens(Path(name).stem)) < MIN_STEM_TOKENS and not exact_short_names:
                continue
            sp = verbatim_name_span(question, name)
            if sp is not None:
                spans[key] = sp
    remaining = [k for k, sp in spans.items() if not any(contained(sp, o) for o in spans.values())]
    scope_ids: list[str] = []
    scope_files: list[str] = []
    if len(remaining) == 1:
        scope_ids = list(versions[remaining[0]])
        scope_files = [display[remaining[0]]]
    return QuerySignals(
        scope_version_ids=scope_ids,
        scope_files=scope_files,
        has_period=has_period(question),
        number_forms=number_forms(question),
    )


_QUOTED_FILE_RE = re.compile(
    rf"[{_QUOTE_OPEN}]\s*([^{_QUOTE_OPEN}{_QUOTE_CLOSE}\n]{{3,200}}?\.(?:txt|pdf|docx?|xlsx?|csv|pptx?|md|html?|eml|msg|rtf))\s*[{_QUOTE_CLOSE}]",
    re.IGNORECASE,
)

# A question can only EXPLICITLY name a file (see `_explicit_matches`, `verbatim_name_span`) if it carries a quote, a
# file noun or something that looks like an extension. Without any of these no name can match, so the ineligible
# names need not even be loaded (M-B3: bounded cost on the common question).
# RR-ABS-1: a file name typed WITHOUT quotes (`Compare Kestrel.pdf with Nettle.pdf`). Only a hyphenated / underscored /
# digit-bearing / upper-case name counts (see `looks_like_file_name`), and only next to a file that exists.
_BARE_FILE_RE = re.compile(
    r"(?<![\w./\\-])([A-Za-z0-9][\w-]*(?:[.][\w-]+)*\.(?:txt|pdf|docx?|xlsx?|csv|pptx?|md|html?|eml|msg|rtf))(?![\w-])",
    re.IGNORECASE,
)
_EXT_HINT_RE = re.compile(r"\.[A-Za-z0-9]{1,8}(?![A-Za-z0-9])")
_OPEN_QUOTE_HINT_RE = re.compile(rf"(?<![A-Za-z0-9])[{_QUOTE_OPEN}]")        # an OPENING quote (a possessive `'s` is not one)
_NOUN_HINT_RE = re.compile(r"(?<![A-Za-z0-9])(?:" + "|".join(_FILE_NOUNS) + r")s?(?![A-Za-z0-9])", re.IGNORECASE)
_PROSE_WORDS = frozenset(
    "the a an of to in for is are was were be this that it its and or on at by with from as not do does did can may must "
    "should will would which what who whom how when where why if then than".split()
)


def may_name_a_file(question: str) -> bool:
    """Cheap necessary condition for any explicit file reference (never a decision on its own)."""
    return bool(_OPEN_QUOTE_HINT_RE.search(question) or _NOUN_HINT_RE.search(question) or _EXT_HINT_RE.search(question))


def looks_like_file_name(quoted: str) -> bool:
    """True when a quoted string that ends in a known extension is CONFIDENTLY a file name rather than quoted
    prose: no sentence punctuation, at most 12 words, and either a name-like character (digit, `_`, `-`, `,`,
    parentheses, an upper-case run or a camel-case join) or no lowercase prose words ("the", "of", "is", ...).
    Heuristic, deliberately conservative in the direction of NOT refusing: `see the clause.pdf` is prose."""
    q = quoted.strip()
    if not q or any(c in q for c in "?!;:\n") or re.search(r"\.\s+\S", q):
        return False
    words = q.split()
    if len(words) > 12:
        return False
    if re.search(r"[0-9_(),\-]", q) or re.search(r"[A-Z]{2,}", q) or re.search(r"[a-z][A-Z]", q):
        return True
    stem_words = re.split(r"[\s._-]+", Path(q).stem.lower())
    return not any(w in _PROSE_WORDS for w in stem_words if w)


@dataclass(frozen=True)
class NamedSources:
    """Files a question EXPLICITLY names (the same explicitness as `extract_signals`, plus the verbatim full file
    name), by what they are today. Lower-cased names. A mention is an identity hint only."""

    available: tuple[str, ...] = ()    # held by at least one eligible version
    unavailable: tuple[str, ...] = ()  # held ONLY by ineligible versions (revoked, superseded, pending, failed)
    unknown: tuple[str, ...] = ()      # a quoted file-like name that no version the library has ever held carries


def find_named_sources(
    question: str, eligible_names: Sequence[str], ineligible_names: Sequence[str], *, exact_short_names: bool = False,
) -> NamedSources:
    """Every explicitly named file, classified. A name that any eligible version carries is available even when an
    older version of it is not (a re-ingested file); the longest name wins over a name contained in its span.

    `unknown` lists quoted strings that CONFIDENTLY look like file names (`looks_like_file_name`) and that no version
    ever carried. A one-word stem (`"budget.xlsx"`) counts only next to another named file, because a lone one-word
    name is too often a generic example, not a source (the same MIN_STEM_TOKENS rule that stops it scoping)."""
    elig = {n.lower(): n for n in eligible_names}
    inel = {n.lower(): n for n in ineligible_names if n.lower() not in elig}
    ql = question.lower()
    spans: dict[str, tuple[int, int]] = {}
    for key, name in (*elig.items(), *inel.items()):
        toks = _name_tokens(name)
        if (len(toks) < MIN_STEM_TOKENS and not exact_short_names) or not all(t in ql for t in toks):
            continue                                   # cheap prefilter (every stem token present) before any regex
        span = _explicit_matches(question, name) or verbatim_name_span(question, name)
        if span is not None:
            spans[key] = span

    def contained(a: tuple[int, int], b: tuple[int, int]) -> bool:
        return b[0] <= a[0] and a[1] <= b[1] and a != b

    keep = [k for k, sp in spans.items() if not any(contained(sp, o) for o in spans.values())]
    unknown: list[str] = []
    for m in _QUOTED_FILE_RE.finditer(question):
        quoted = m.group(1).strip().lower()
        if quoted in elig or quoted in inel or any(quoted in k or k in quoted for k in spans):
            continue
        if not looks_like_file_name(m.group(1)):
            continue
        if len(_stem_tokens(Path(quoted).stem)) < MIN_STEM_TOKENS and not keep and not exact_short_names:
            continue
        if quoted not in unknown:
            unknown.append(quoted)
    if keep or exact_short_names:
        for m in _BARE_FILE_RE.finditer(question):
            bare = m.group(1).strip().lower()
            if bare in elig or bare in inel or bare in unknown or any(bare in k or k in bare for k in spans):
                continue
            if exact_short_names or (re.search(r"[-_0-9]", bare) and looks_like_file_name(m.group(1))):
                unknown.append(bare)
    return NamedSources(
        available=tuple(sorted(k for k in keep if k in elig)),
        unavailable=tuple(sorted(k for k in keep if k in inel)),
        unknown=tuple(unknown),
    )


# ---------------------------------------------------------------------------
# Ambiguous-period detection (after retrieval, on the included chunks)
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class AmbiguityOption:
    file: str
    fiscal_year: str
    context_lines: list[str]  # the workbook's own units/scope lines, verbatim


@dataclass(frozen=True)
class PeriodAmbiguity:
    options: list[AmbiguityOption]

    def to_dict(self) -> dict:
        return {
            "reason": "period",
            "options": [{"file": o.file, "fiscal_year": o.fiscal_year} for o in self.options],
        }


def normalize_fiscal_year(label: str) -> str | None:
    """`FY25-26` / `FY 2025/2026` / `FY2025-26` -> `FY2025-26` (a label
    normalisation only; the first year's century is taken as 20xx)."""
    m = _FY.search(label)
    if not m:
        return None
    start, end = m.group(1), m.group(2)
    start4 = start if len(start) == 4 else "20" + start
    return f"FY{start4}-{end[-2:]}"


def _fiscal_labels(context: Sequence[str]) -> list[str]:
    labels: list[str] = []
    for line in context:
        for item in fiscal_year_items(line)[::2]:  # as written; skip the spaced twin
            norm = normalize_fiscal_year(item)
            if norm and norm not in labels:
                labels.append(norm)
    return labels


def _note_context_lines(context: Sequence[str]) -> list[str]:
    """The workbook's own unit/scope lines, verbatim: stored context minus the
    bare fiscal-year labels, period labels and per-row month expansions."""
    keep: list[str] = []
    for line in context:
        stripped = line.strip()
        if (
            not stripped
            or _NOISE_CONTEXT_RE.match(stripped)
            or re.fullmatch(r"(?:Q[1-4]|H[12])", stripped)
            or re.fullmatch(r"[A-Z][a-z]+(?: \d{4})?", stripped) and not re.search(r"[:()]", stripped)
        ):
            continue
        if stripped not in keep:
            keep.append(stripped)
    return keep[:_MAX_NOTE_CONTEXT_LINES]


def detect_period_ambiguity(included: Sequence[ResolvedEvidence]) -> PeriodAmbiguity | None:
    """Ambiguous period: the INCLUDED chunks come from two or more evidence
    versions that share a sheet name but carry different fiscal-year labels
    (from the unit context the workbook itself states). Versions without any
    fiscal-year label never count. Same labels (e.g. actual vs budget of one
    fiscal year) are NOT detected: see the module docstring.

    Returns the options (file, fiscal year, verbatim context lines) of every
    version involved, in first-seen (rank) order; None when unambiguous, or when
    the top-ranked chunk is not part of the conflict. `included` is rank-ordered
    (best first)."""
    by_version: dict[str, list[ResolvedEvidence]] = {}
    for chunk in included:
        by_version.setdefault(chunk.evidence_version_id, []).append(chunk)

    info: dict[str, tuple[str, frozenset[str], list[str], set[str]]] = {}
    for version_id, chunks in by_version.items():
        context: list[str] = []
        sheets: set[str] = set()
        for chunk in chunks:
            if chunk.sheet:
                sheets.add(chunk.sheet.strip().lower())
            for line in chunk.context:
                if line not in context:
                    context.append(line)
        labels = _fiscal_labels(context)
        if not labels or not sheets:
            continue
        info[version_id] = (chunks[0].source_display_name, frozenset(labels), context, sheets)

    involved: list[str] = []
    ids = list(info)
    for i, a in enumerate(ids):
        for b in ids[i + 1:]:
            if info[a][1] != info[b][1] and info[a][3] & info[b][3]:
                for v in (a, b):
                    if v not in involved:
                        involved.append(v)
    # The best-ranked chunk must itself belong to the conflict: a spreadsheet
    # pair that only appears as lower-ranked noise behind an unrelated top hit
    # (e.g. a warehouse question that also retrieved two revenue workbooks) is
    # not an ambiguity of THIS question.
    if not involved or included[0].evidence_version_id not in involved:
        return None
    involved.sort(key=ids.index)
    options = [
        AmbiguityOption(
            file=info[v][0],
            fiscal_year=" / ".join(sorted(info[v][1])),
            context_lines=_note_context_lines(info[v][2]),
        )
        for v in involved
    ]
    return PeriodAmbiguity(options=options)
