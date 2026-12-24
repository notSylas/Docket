"""Bottom-up candidate programs for table questions (research module DIR-01, no model calls).

Instead of asking a model to write a plan, the feasible programs are *built* from the authorized table records and
then ranked:

1. link the question to tables, columns, cell values, periods and typed thresholds (lexical + typed constraints);
2. build every program the closed plan language allows over those links (lookup, count, sum, average, min, max,
   difference, compare), executing the filters in memory with the engine's own matcher so a candidate only exists if
   its filters select what the plan claims;
3. reject programs that break a hard constraint, counting each reason;
4. rank the survivors by how much of the question they explain (IDF weighted) minus what they add that the question
   did not ask for;
5. `select` answers only when one program clearly leads; otherwise it says "ambiguous" or "unresolved".

Identifiers (table, row, column, value) always come from the record, never from the question text.
"""

from __future__ import annotations

import itertools
import math
import re
import time
from collections import Counter
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

from docket.intelligence.tables import answer as _answer
from docket.intelligence.tables import rowscan as _rowscan
from docket.intelligence.tables import semantic as _semantic
from docket.intelligence.tables.engine import TableEngine, _cell, _Context, _matching
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import Aggregate, Count, Filter, Lookup, Pairwise, Plan, Side
from docket.intelligence.tables.projection import (
    BASE_YEAR, SPECIAL_QUALIFIERS, measure_qualifiers, mentions_percent, propagate_header_years, source_aliases,
    states_level, units_in,
)
from docket.intelligence.tables.query import TableOutcome
from docket.intelligence.tables.rowscan import RowScan
from docket.intelligence.tables.units import _header_units, cell_text, is_label_column, is_missing, parse_amount

@dataclass(frozen=True)
class Variant:
    """Ablation switches. `A0` is the DIR-01 behaviour, bit for bit; every switch only adds source-supported structure."""
    year_propagation: bool = False   # header years carried over a run of month-only columns (item 1)
    aliases: bool = False            # acronyms defined in the table's own labels (item 2)
    qualifiers: bool = False         # level / change / percent change / index and unit checks (item 3)
    construction_fixes: bool = False  # price-base years, difference / count cues, thresholds (item 4)
    captions: bool = False           # recovered caption lines are used like stored context (item 5)
    doc_affinity: bool = False       # a month/year naming the document ("the June 2024 release") scores the file name
    instruction_words: bool = False  # formatting words ("round", "decimals") are not content; unexplained content is penalised
    row_scan: bool = False           # count of one row's cells across a period range that meet a threshold
    semantic: bool = False           # embedding re-rank of the top distinct, hard-valid programs (needs an embedder)

    @property
    def name(self) -> str:
        for label, preset in (("A0", A0), ("A1", A1), ("A2", A2), ("A2P", A2P), ("A3", A3)):
            if self == preset:
                return label
        return "custom:" + "".join("1" if v else "0" for v in (
            self.year_propagation, self.aliases, self.qualifiers, self.construction_fixes, self.captions,
            self.doc_affinity, self.instruction_words, self.row_scan, self.semantic))


A0 = Variant()
A1 = Variant(year_propagation=True, aliases=False, qualifiers=False, construction_fixes=False, captions=True)
A2 = Variant(True, True, True, True, True)
A2P = Variant(True, True, True, True, True, doc_affinity=True, instruction_words=True, row_scan=True)
A3 = Variant(True, True, True, True, True, doc_affinity=True, instruction_words=True, row_scan=True, semantic=True)

# --- weights (all named, all tunable) ---------------------------------------------------------------------------
W_COVER = 10.0        # share of IDF-weighted question tokens the program explains
W_PENALTY = 3.0       # unexplained header tokens of the measure column(s), as a share of that header's weight
W_EXACT = 0.4         # per filter bound by a whole cell value
W_SPEC = 0.3          # per extra token of a bound value (longer span = more specific)
W_PERIOD = 0.6        # per question period the program binds
W_CUE = 1.5           # operation agrees with a cue (or no cue and a plain lookup)
W_CUE_MISS = 1.0      # operation disagrees with the cues
W_RANGE_IN = 0.3      # threshold inside the observed range of its column
W_RANGE_OUT = 3.0     # threshold far outside the observed range
W_THRESHOLD_MISS = 2.5  # a threshold stated in the question that the program does not apply
NAME_SHARE = 0.5      # a token explained only by file name / caption counts this much
PREFIX_PART = 0.6     # weight of a header part that is not the last (group prefixes)
W_TABLE_NO = 4.0      # R2: the question names "Table N" and the table is (or is not) captioned with that number
W_PARENT = 2.0        # R3: parent-section words of a bound row that the question does not mention
W_QUAL = 2.0          # a change / percent-change / index qualifier of the measure that the question never mentions
W_DOC = 3.0           # doc_affinity: the file name states the month/year the question names (or a different one)
W_UNEXPLAINED = 0.8   # instruction_words: IDF share of question content words the program explains nowhere
MIN_SCORE = 5.0
MARGIN = 0.75

MAX_TABLES = 4
MAX_ITEMS = 12
MAX_FILTERS = 4
MAX_PROGRAMS = 3000   # per table
_OPS = ("lookup", "count", "sum", "average", "min", "max")
_NUMERIC_OPS = frozenset({"sum", "average", "min", "max", "difference", "compare"})

# --- language -----------------------------------------------------------------------------------------------------
_STOP = frozenset(
    "a an the of in on at to for from by with and or is are was were be been being do does did has have had how what which "
    "who whom whose when where why there that this these those it its as per than then if into onto over under about "
    "between among me my please tell give show find list value values can could would should will shall any all each every "
    "also only both either not no yes i you we they he she them their our your his her much many".split()
)
_DOC_WORDS = frozenset(
    "table tables figure sheet sheets report file files workbook spreadsheet pdf csv excel chart page pages appendix "
    "release dataset document documents section row rows column columns data".split()
)
# Words that ask for a format or an answer style, not for data (closed and generic; "thousand" is a scale unit and is NOT here).
_INSTRUCTION = frozenset(
    "round rounded rounding decimal place nearest approximately approximate according accord give tell show state exact "
    "exactly please".split()
)
_RANGE_WORDS = frozenset("month year quarter through thru until".split())
_NUMBER_WORDS = frozenset("zero one two three four five six seven eight nine ten".split())
_COMMON_CAPS = _STOP | _DOC_WORDS | frozenset("usd gbp eur inr q1 q2 q3 q4 i".split())
_WEEKDAYS = frozenset("monday tuesday wednesday thursday friday saturday sunday".split())
_MONTHS = {
    "january": "jan", "february": "feb", "march": "mar", "april": "apr", "may": "may", "june": "jun", "july": "jul",
    "august": "aug", "september": "sep", "october": "oct", "november": "nov", "december": "dec",
    "jan": "jan", "feb": "feb", "mar": "mar", "apr": "apr", "jun": "jun", "jul": "jul", "aug": "aug", "sep": "sep",
    "sept": "sep", "oct": "oct", "nov": "nov", "dec": "dec",
}
_MONTH_WORD = "|".join(sorted(_MONTHS, key=len, reverse=True))
_MONTH_ORDER = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_CUES = {  # operation -> words in the question that state it (stemmed)
    "count": {"many", "number", "count"}, "sum": {"total", "combined", "sum", "altogether"},
    "average": {"average", "mean", "avg"}, "min": {"lowest", "smallest", "minimum", "least", "fewest", "cheapest"},
    "max": {"highest", "largest", "maximum", "greatest", "biggest", "peak"},
    "difference": {"difference", "grew", "grow", "growth", "change", "changed", "more", "less", "larger", "higher",
                   "lower", "greater", "smaller", "bigger", "increase", "decrease", "increased", "decreased"},
    "compare": {"compare", "versus", "vs"},
}
_CUE_RE = {
    "count": r"\bhow many\b|\bnumber of\b|\bcount\b",
    "sum": r"\btotal\b|\bcombined\b|\bsum\b|\baltogether\b",
    "average": r"\baverage\b|\bmean\b|\bavg\b",
    "min": r"\b(?:lowest|smallest|minimum|fewest|cheapest|least)\b",
    "max": r"\b(?:highest|largest|maximum|greatest|biggest|peak)\b",
    "difference": r"\bhow much (?:more|less|larger|higher|lower|greater|smaller|bigger)\b|\bdifference\b|\bgrew\b|\bgrow(?:n|th)?\b"
                  r"|\bchange[ds]? (?:between|from)\b|\b(?:increase|decrease)[ds]? (?:between|from)\b",
    "compare": r"\bcompare\b|\bversus\b|\bvs\b|\bwhich (?:is|was|has) (?:higher|larger|greater|lower|smaller)\b",
    "filter": r"\blist\b|\bshow all\b|\bevery\b",
}
_THRESHOLDS = {  # phrase -> (op, noun the comparative implies)
    "more than": ("gt", ""), "greater than": ("gt", ""), "bigger than": ("gt", ""), "larger than": ("gt", ""),
    "higher than": ("gt", ""), "over": ("gt", ""), "above": ("gt", ""), "exceeding": ("gt", ""), "exceeds": ("gt", ""),
    "older than": ("gt", "age"), "heavier than": ("gt", "weight"), "longer than": ("gt", "length"),
    "taller than": ("gt", "height"), "after": ("gt", ""), "later than": ("gt", ""),
    "at least": ("gte", ""), "no less than": ("gte", ""), "not less than": ("gte", ""), "minimum of": ("gte", ""),
    "less than": ("lt", ""), "fewer than": ("lt", ""), "lower than": ("lt", ""), "smaller than": ("lt", ""),
    "under": ("lt", ""), "below": ("lt", ""), "younger than": ("lt", "age"), "lighter than": ("lt", "weight"),
    "shorter than": ("lt", "length"), "before": ("lt", ""), "earlier than": ("lt", ""), "cheaper than": ("lt", "price"),
    "at most": ("lte", ""), "no more than": ("lte", ""), "not more than": ("lte", ""), "up to": ("lte", ""),
    "maximum of": ("lte", ""), "exactly": ("eq", ""), "equal to": ("eq", ""),
}
_THRESHOLDS_FIX = {
    **_THRESHOLDS, "no fewer than": ("gte", ""), "not fewer than": ("gte", ""), "no greater than": ("lte", ""),
    "not greater than": ("lte", ""),
}
_THRESHOLD_RE_FIX = re.compile(
    r"(?<![\w])(?P<cue>" + "|".join(sorted(map(re.escape, _THRESHOLDS_FIX), key=len, reverse=True)) + r")\s+\$?"
    r"(?P<num>\d+(?:,\d{3})*(?:\.\d+)?)(?:\s*(?P<scale>million|billion|thousand|trillion|bn|k|m)\b)?"
    r"(?:\s+(?P<unit>[A-Za-z%]+))?", re.IGNORECASE,
)
_THRESHOLD_RE = re.compile(
    r"(?<![\w])(?P<cue>" + "|".join(sorted(map(re.escape, _THRESHOLDS), key=len, reverse=True)) + r")\s+\$?"
    r"(?P<num>\d+(?:,\d{3})*(?:\.\d+)?)(?:\s*(?P<scale>million|billion|thousand|trillion|bn|k|m)\b)?"
    r"(?:\s+(?P<unit>[A-Za-z%]+))?", re.IGNORECASE,
)
_SCALES = {"thousand": 10**3, "k": 10**3, "million": 10**6, "m": 10**6, "billion": 10**9, "bn": 10**9, "trillion": 10**12}
_SYNONYMS = {"weight": {"mass"}, "mass": {"weight"}, "price": {"cost"}, "cost": {"price"}}
_NUMBER_RE = re.compile(r"(?<![\w.])-?\d+(?:,\d{3})*(?:\.\d+)?")
_WORD_RE = re.compile(r"[A-Za-z0-9]+")
_YEAR_RE = re.compile(r"(?<![\w.])(?:19|20)\d{2}(?![\w])|(?<![\w.])2100(?![\w])")


def _stem(word: str) -> str:
    if word.isdigit() or len(word) < 4:
        return word
    if word.endswith("ies") and len(word) > 4:
        return word[:-3] + "y"
    if word.endswith(("sses", "xes", "ches", "shes")):
        return word[:-2]
    if word.endswith("s") and not word.endswith(("ss", "us", "is")):
        return word[:-1]
    return word


def _same(a: str, b: str) -> bool:
    """Equal stems, or two longer words sharing nearly all of the shorter one ("survived"/"survive")."""
    if a == b:
        return True
    if min(len(a), len(b)) < 5 or a.startswith("m:") or b.startswith("m:"):
        return False
    common = sum(1 for _ in itertools.takewhile(lambda p: p[0] == p[1], zip(a, b, strict=False)))
    return common >= max(5, min(len(a), len(b)) - 2)


def _hit(token: str, others: Iterable[str]) -> bool:
    return any(_same(token, o) for o in others)


def _words(text: str) -> list[tuple[str, int, int]]:
    """Canonical words with character offsets: lowercase, stemmed, months as ``m:xxx`` (a footnote letter after a
    month, as in "May r", is dropped), "'s" removed."""
    text = text.replace("’", "'")
    found = [(m.group(0), m.start(), m.end()) for m in _WORD_RE.finditer(re.sub(r"'s\b", "", text))]
    out: list[tuple[str, int, int]] = []
    for index, (word, start, end) in enumerate(found):
        low = word.lower()
        near_year = any(re.fullmatch(r"(?:19|20)\d{2}", found[j][0]) for j in (index - 1, index + 1) if 0 <= j < len(found))
        if low in _MONTHS and (low not in ("may", "march") or word[0].isupper() or near_year):
            out.append((f"m:{_MONTHS[low]}", start, end))
        elif len(low) == 1 and low.isalpha() and out and out[-1][0].startswith("m:"):
            continue
        else:
            out.append((_stem(low), start, end))
    return out


def _canon(text: str) -> tuple[str, ...]:
    """A cell value or heading as comparable tokens: accounting prefix and leading dots removed."""
    text = re.sub(r"^\s*(?:equals|equal to|plus|less|add|minus)\s*:\s*", "", text, flags=re.IGNORECASE)
    return tuple(w for w, _, _ in _words(text.lstrip(" .")))


# --- constraints --------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class Period:
    kind: str  # year | month | quarter | month_year | quarter_year | date
    raw: str
    year: str | None = None
    month: str | None = None   # "jan".."dec"
    quarter: str | None = None  # "q1".."q4"
    date: str | None = None
    start: int = 0


@dataclass(frozen=True)
class Threshold:
    op: str
    number: Decimal
    raw: str
    unit: str = ""
    link: str = ""  # a noun implied by the comparative ("older" -> "age")
    start: int = 0


@dataclass(frozen=True)
class Constraints:
    operation_cues: tuple[str, ...]
    entities: tuple[str, ...]
    periods: tuple[Period, ...]
    thresholds: tuple[Threshold, ...]
    negated: bool
    tokens: tuple[str, ...]
    numbers: tuple[Decimal, ...]
    question: str = ""
    document_periods: tuple[Period, ...] = ()  # periods that name the document ("the June 2024 release"), not data


_QUARTER_RE = re.compile(r"\bQ([1-4])(?:\s*(?:of\s+)?((?:19|20)\d{2}))?\b|\b(first|second|third|fourth) quarter(?:\s+of\s+((?:19|20)\d{2}))?",
                         re.IGNORECASE)
_ORD = {"first": "q1", "second": "q2", "third": "q3", "fourth": "q4"}
_DATE_RE = re.compile(r"\b((?:19|20)\d{2})-(\d{2})-(\d{2})\b|\b(\d{1,2})/(\d{1,2})/((?:19|20)\d{2})\b")
_MONTH_YEAR_RE = re.compile(rf"\b({_MONTH_WORD})\b\.?,?\s+((?:19|20)\d{{2}})\b", re.IGNORECASE)
_MONTH_RE = re.compile(rf"\b({_MONTH_WORD})\b", re.IGNORECASE)


def _periods(text: str, blocked: Iterable[tuple[int, int]] = ()) -> list[Period]:
    taken = list(blocked)
    found: list[Period] = []

    def free(a: int, b: int) -> bool:
        return not any(a < y and x < b for x, y in taken)

    def add(period: Period, a: int, b: int) -> None:
        taken.append((a, b))
        found.append(period)

    for m in _DATE_RE.finditer(text):
        if free(*m.span()):
            iso = m.group(0) if m.group(1) else f"{m.group(6)}-{int(m.group(4)):02d}-{int(m.group(5)):02d}"
            add(Period("date", m.group(0), year=iso[:4], date=iso, start=m.start()), *m.span())
    for m in _QUARTER_RE.finditer(text):
        if free(*m.span()):
            quarter = f"q{m.group(1)}" if m.group(1) else _ORD[m.group(3).lower()]
            year = m.group(2) or m.group(4)
            add(Period("quarter_year" if year else "quarter", m.group(0), year=year, quarter=quarter, start=m.start()), *m.span())
    for m in _MONTH_YEAR_RE.finditer(text):
        word = m.group(1)
        if free(*m.span()):
            add(Period("month_year", m.group(0), year=m.group(2), month=_MONTHS[word.lower()], start=m.start()), *m.span())
    for m in _MONTH_RE.finditer(text):
        word = m.group(1)
        if free(*m.span()) and (word.lower() not in ("may", "march") or word[0].isupper()):
            add(Period("month", m.group(0), month=_MONTHS[word.lower()], start=m.start()), *m.span())
    for m in _YEAR_RE.finditer(text):
        if free(*m.span()):
            add(Period("year", m.group(0), year=m.group(0), start=m.start()), *m.span())
    return sorted(found, key=lambda p: p.start)


def _entities(question: str) -> list[str]:
    found = [m.group(1).strip() for m in re.finditer(r"[\"“]([^\"”]{2,80})[\"”]", question)]
    plain = re.sub(r"[\"“][^\"”]*[\"”]", " ", question)
    pieces = [(m.group(0), m.start()) for m in re.finditer(r"[A-Za-z][A-Za-z0-9&'’.-]*", plain)]
    run: list[str] = []

    def flush() -> None:
        while run and run[-1] in ("of", "&", "de"):
            run.pop()
        if run:
            found.append(" ".join(run))
        run.clear()

    for index, (word, start) in enumerate(pieces):
        word = word.rstrip(".'’")
        low = word.lower()
        before = plain[:start].rstrip()
        sentence_start = not before or before[-1] in ".?!:;"
        acronym = len(word) >= 2 and word.isupper() and low not in _COMMON_CAPS and not re.fullmatch(r"Q[1-4]", word)
        capital = word[:1].isupper() and not sentence_start and low not in _COMMON_CAPS and low not in _MONTHS \
            and low not in _WEEKDAYS and not word.isupper()
        if acronym or capital:
            run.append(word)
        elif run and low in ("of", "&", "de") and index + 1 < len(pieces) and pieces[index + 1][0][:1].isupper():
            run.append(low)
        else:
            flush()
    flush()
    return list(dict.fromkeys(e for e in found if e))


_DOC_NOUN_RE = re.compile(r"^(?:\W+[\w'&.-]+){0,7}?\W+(?:release|report|edition|issue|publication|bulletin|statement|minutes|filing|version)\b", re.IGNORECASE)


def _document_reference(text: str, period: Period) -> bool:
    """A month or date that names the document ("the June 2024 release", "the March 2024 BEA ... report") selects a
    document; it is not a data period the table must contain. DIR-01 revision R1 (after the first replay)."""
    if period.kind not in ("month_year", "quarter_year", "year", "month"):
        return False
    return bool(_DOC_NOUN_RE.match(text[period.start + len(period.raw):]))


_PCT_CHANGE = re.compile(r"\b(?:percent(?:age)?|pct)\s+change\b|%\s*change\b", re.IGNORECASE)
_HOWMANY_COMPARE = re.compile(r"\bhow many\b(?:\s+[\w-]+){0,4}?\s+(?:more|fewer|less|greater)\b(?!\s+than\s+\$?\d)")
_MOVE = re.compile(r"\b(?:grew|grow|grown|growth|increased?|decreased?|fell|rose|dropped|declined)\b")
_FROM_TO = re.compile(r"\b(?:from|between)\b.+?\b(?:to|and|until|through)\b")


def _fixed_cues(low: str, periods: int, entities: int) -> tuple[str, ...]:
    """Operation cues with the DIR-01 construction defects removed: "percent change" is a measure, not a difference;
    "how many more/fewer ... than" is a difference, never a count; "at least" is a threshold, not a minimum."""
    compare = _HOWMANY_COMPARE.search(low)
    plain = _PCT_CHANGE.sub(" ", low)
    pairs = periods >= 2 or entities >= 2
    moved = bool(_MOVE.search(plain) and _FROM_TO.search(plain))
    changed = bool(re.search(r"\bchange[ds]?\b", plain) and _FROM_TO.search(plain) and pairs)
    patterns = {
        "count": lambda: not compare and re.search(_CUE_RE["count"], low),
        "min": lambda: re.search(r"\b(?:lowest|smallest|minimum|fewest|cheapest)\b|(?<!at )\bleast\b", low),
        "difference": lambda: compare or moved or changed or re.search(
            r"\bdifference\b|\bhow much (?:more|less|larger|higher|lower|greater|smaller|bigger)\b", low),
    }
    return tuple(op for op, pattern in _CUE_RE.items() if (patterns[op]() if op in patterns else re.search(pattern, low)))


def extract_constraints(question: str, fixes: bool = False, instruction_words: bool = False) -> Constraints:
    text = " ".join(question.split())
    low = text.lower()
    cues = tuple(op for op, pattern in _CUE_RE.items() if re.search(pattern, low))
    thresholds: list[Threshold] = []
    blocked: list[tuple[int, int]] = []
    threshold_re, table = (_THRESHOLD_RE_FIX, _THRESHOLDS_FIX) if fixes else (_THRESHOLD_RE, _THRESHOLDS)
    for m in threshold_re.finditer(text):
        number = Decimal(m.group("num").replace(",", ""))
        if m.group("scale"):
            number *= _SCALES[m.group("scale").lower()]
        unit = (m.group("unit") or "").lower()
        if unit in _STOP or unit in _MONTHS or unit.isdigit():
            unit = ""
        end = m.end("unit") if unit else (m.end("scale") if m.group("scale") else m.end("num"))
        op, link = table[m.group("cue").lower()]
        thresholds.append(Threshold(op, number, text[m.start():end], unit, link, m.start()))
        blocked.append((m.start(), end))
    base_years = [(a + y.start(), a + y.end()) for m in BASE_YEAR.finditer(text) if fixes
                  for a in (m.start(),) for y in _YEAR_RE.finditer(m.group(0))]  # a price-base label is not a period
    every = _periods(text, blocked + base_years)
    periods = [p for p in every if not _document_reference(text, p)]
    document_periods = tuple(p for p in every if _document_reference(text, p))
    spans = [(m.start(), m.end()) for m in _NUMBER_RE.finditer(text)]
    numbers = tuple(Decimal(text[a:b].replace(",", "")) for a, b in spans)
    period_spans = [(p.start, p.start + len(p.raw)) for p in periods]
    tagged = _words(text)
    formatting: set[int] = set()
    if instruction_words:
        for i, (w, _, _) in enumerate(tagged):
            if w in _INSTRUCTION:
                formatting.add(i)
            elif w in _NUMBER_WORDS and i + 1 < len(tagged) and tagged[i + 1][0] in ("decimal", "place", "digit"):
                formatting.add(i)  # "to two decimals" asks for a format; a number word elsewhere stays content
    words = [
        w for i, (w, a, b) in enumerate(tagged)
        if w not in _STOP and not w.startswith("m:") and not w.isdigit() and len(w) > 1 and i not in formatting
        and not any(x <= a < y for x, y in blocked + period_spans)
    ]
    negated = bool(re.search(r"\bnot\b|\bnever\b|\bwithout\b|n't\b", low))
    entities = tuple(_entities(text))
    if fixes:
        cues = _fixed_cues(low, len(periods), len(entities))
    return Constraints(cues, entities, tuple(periods), tuple(thresholds), negated, tuple(words), numbers, text,
                       document_periods)


# --- result types -------------------------------------------------------------------------------------------------
@dataclass
class Candidate:
    plan: Plan | RowScan
    version_id: str
    table_id: str
    document: str
    signature: str
    score: float
    features: dict
    reasons: list[str]
    facts: dict = field(default_factory=dict)  # program facts for the semantic descriptor (only built when `semantic` is on)


@dataclass
class Generation:
    candidates: list[Candidate]
    considered: int = 0
    pruned: int = 0
    rejected: dict[str, int] = field(default_factory=dict)
    tables_considered: int = 0
    tables_linked: int = 0
    unbound_entities: list[str] = field(default_factory=list)
    unbound_periods: list[str] = field(default_factory=list)
    seconds_generate: float = 0.0
    seconds_rank: float = 0.0
    constraints: Constraints | None = None
    variant: str = "A0"
    semantic: bool = False  # the variant asks for the semantic re-rank


@dataclass
class Selection:
    status: str  # selected | ambiguous | unresolved | not_applicable
    candidate: Candidate | None
    margin: float
    reason: str
    runner_up: Candidate | None = None
    semantic: dict = field(default_factory=dict)  # audit of the semantic re-rank (cosines, z, whether it changed the top-1)


# --- table view ---------------------------------------------------------------------------------------------------
@dataclass
class _Col:
    col: dict
    name: str
    parts: list[str]
    unique: bool
    label: bool
    kind: str  # numeric | bool | text
    numbers: list[Decimal]
    tokens: list[tuple[str, float]]  # (token, weight) of the non-period header parts
    years: set = field(default_factory=set)
    months: set = field(default_factory=set)
    quarters: set = field(default_factory=set)
    discrete: bool = False
    truthy: str | None = None
    falsy: str | None = None
    unit: tuple = ()
    year: str | None = None      # the year a month-only header resolves to (variant year_propagation)
    year_prov: str = ""          # explicit | inferred_by_sequence | unresolved

    @property
    def numeric(self) -> bool:
        return self.kind in ("numeric", "bool")


def _number(cell: dict | None) -> Decimal | None:
    if cell is None or is_missing(cell):
        return None
    if cell.get("value_type") == "boolean":
        return Decimal(int(bool(cell.get("value"))))
    derived = cell.get("derived") or {}
    try:
        if derived.get("type") == "number" and derived.get("number") is not None:
            return Decimal(str(derived["number"]))
        if cell.get("value_type") == "number":
            return Decimal(str(cell["value"]))
    except InvalidOperation:
        return None
    parsed = parse_amount(cell_text(cell))
    return parsed[0] if parsed else None


def _strip_base(text: str) -> str:
    """A price-base year ("chained (2017) dollars", "2017=100") is a label, not a period: blank its digits."""
    return BASE_YEAR.sub(lambda m: re.sub(r"(?:19|20)\d{2}", " ", m.group(0)), text)


def _pinfo(texts: Iterable[str]) -> tuple[set, set, set]:
    years: set = set()
    months: set = set()
    quarters: set = set()
    for text in texts:
        for p in _periods(text):
            if p.year:
                years.add(p.year)
            if p.month:
                months.add(p.month)
            if p.quarter:
                quarters.add(p.quarter)
    return years, months, quarters


def _path(row: dict) -> tuple[str, ...]:
    return tuple((row.get("context") or {}).get("path") or ())


class _View:
    """One authorized table, read once into the forms the generator needs."""

    def __init__(self, version_id: str, record: dict, ordinal: int, caption: tuple[str, ...] = (), variant: Variant = A0):
        self.variant = variant
        self.doc_aliases: dict = {}
        self.context_lines: list[str] = []
        self.preamble_lines: list[str] = []
        self.recovered = False
        self.aliases: dict[str, tuple[str, ...]] = {}
        self.alias_canon: dict[str, tuple[str, ...]] = {}
        self.version_id = version_id
        self.record = record
        self.table = record["tables"][ordinal]
        self.ordinal = ordinal
        self.document = record["identity"]["file_name"]
        self.rows = [r for r in self.table["rows"] if r.get("role") != "section"]
        self.ctx = _Context(version_id, record, self.table, {})
        self.cache: dict = {}
        names = [self.document, self.table.get("sheet") or "", *caption]
        for item in self.table.get("preamble") or []:
            names += [str(v) for v in (item.get("cells") or {}).values()] if isinstance(item, dict) else [str(item)]
        self.preamble_lines = names[2 + len(caption):]
        self.doc_numbers: set = set()
        self.table_numbers = {n for text in names for n in re.findall(r"\btable\s+(\d+(?:\.\d+)?)", text.lower())}
        self.name_tokens = {w for text in names for w, _, _ in _words(text.replace("_", " "))}
        self.cols = [self._column(c) for c in self.table["columns"]]
        counts = Counter(" ".join(c.name.split()).casefold() for c in self.cols)
        for c in self.cols:
            c.unique = counts[" ".join(c.name.split()).casefold()] == 1
        self.by_id = {c.col["id"]: c for c in self.cols}
        if variant.year_propagation:
            for c, (year, how) in zip(self.cols, propagate_header_years([c.parts for c in self.cols]), strict=True):
                c.year, c.year_prov = year, how
                if year:
                    c.years.add(year)
        texts = [t for c in self.cols for t in c.parts]
        self.values: dict[tuple, list[tuple[_Col, str, tuple[str, ...]]]] = {}
        seen: set = set()
        for c in self.cols:
            if c.kind == "numeric" and not c.label:
                continue
            for row in self.rows:
                text = cell_text(_cell(row, c.col)).strip()
                if not text or (c.kind == "bool" and not c.label):
                    continue
                key = (c.col["id"], text, _path(row) if c.label else ())
                if key in seen:
                    continue
                seen.add(key)
                tokens = _canon(text)
                if tokens and not all(t in _STOP for t in tokens) and not (not c.label and all(t.isdigit() for t in tokens)):
                    self.values.setdefault(tokens, []).append((c, text, key[2]))
                    texts.append(" / ".join((*key[2], text)))
        self.years, self.months, self.quarters = _pinfo([_strip_base(t) for t in texts] if variant.construction_fixes else texts)
        self.years |= {c.year for c in self.cols if c.year}
        if variant.aliases:
            self._build_aliases()
        self.token_set = set(self.name_tokens) | {t for c in self.cols for t, _ in c.tokens} | {t for k in self.values for t in k}

    def add_context(self, lines: Iterable[str], *, recovered: bool = False) -> None:
        """Caption lines (stored context, or recovered from the source) name the table like its file name does."""
        lines = list(lines)
        self.name_tokens |= {w for line in lines for w, _, _ in _words(line)}
        self.table_numbers |= {n for line in lines for n in re.findall(r"\btable\s+(\d+(?:\.\d+)?)", line.lower())}
        self.token_set |= self.name_tokens
        self.context_lines += lines
        self.recovered = self.recovered or (recovered and bool(lines))
        if self.variant.aliases:
            self._build_aliases()
            self.token_set |= {t for k in self.values for t in k}

    def _build_aliases(self) -> None:
        """Acronyms the table itself defines "(ACR)" bind to their expansion and back: extra lookup keys for the values
        whose words are the expansion (or the acronym), and the parenthetical never blocks the bare label."""
        sources = [*(p for c in self.cols for p in c.parts), *self.preamble_lines, *self.context_lines]
        for row in self.table["rows"]:
            sources += list(_path(row))
            if row.get("role") == "section" and row.get("cells"):
                sources.append(cell_text(row["cells"][0]))
        for entries in self.values.values():
            for _, text, path in entries:
                sources += [text, *path]
        self.aliases = source_aliases(sources)
        for acr, expansion in self.doc_aliases.items():  # defined elsewhere in the same document: still the source's own definition
            self.aliases.setdefault(acr, expansion)
        self.alias_canon = {a: tuple(w for w in _canon(" ".join(e)) if w not in _STOP) for a, e in self.aliases.items()}
        added: list[tuple[tuple, tuple]] = []
        for tokens, entries in self.values.items():
            for entry in entries:
                bare = _canon(re.sub(r"\([^)]*\)", " ", entry[1]))
                core = tuple(w for w in bare if w not in _STOP)
                if bare and bare != tokens:
                    added.append((bare, entry))
                for acr, expansion in self.alias_canon.items():
                    if core == expansion:
                        added.append(((acr,), entry))
                    elif core == (acr,):
                        added.append((_canon(" ".join(self.aliases[acr])), entry))
        for key, entry in added:
            held = self.values.setdefault(key, []) if key else []
            if key and not any(e[0] is entry[0] and e[1] == entry[1] and e[2] == entry[2] for e in held):
                held.append(entry)

    def _column(self, col: dict) -> _Col:
        parts = [p for p in (col.get("header_path") or [col["name"]]) if isinstance(p, str)] or [col["name"]]
        years, months, quarters = _pinfo([_strip_base(p) for p in parts] if self.variant.construction_fixes else parts)
        kept = [p for p in parts if not _is_period_part(p)]
        tokens = []
        for index, part in enumerate(kept):
            weight = 1.0 if index == len(kept) - 1 else PREFIX_PART
            tokens += [(t, weight) for t in _canon(part.replace("_", " ")) if not t.startswith("m:") and t not in _STOP and not t.isdigit()]
        cells = [(r, _cell(r, col)) for r in self.rows]
        present = [cell for _, cell in cells if cell is not None and not is_missing(cell)]
        numbers = [n for n in (_number(c) for c in present) if n is not None]
        label = is_label_column(col)
        kind = "text"
        truthy = falsy = None
        if present and len(numbers) >= 0.8 * len(present):
            kind = "numeric"
            if {n for n in numbers} <= {Decimal(0), Decimal(1)} or all(c.get("value_type") == "boolean" for c in present):
                kind = "bool"
                for c in present:
                    n = _number(c)
                    if n == 1 and truthy is None:
                        truthy = cell_text(c)
                    if n == 0 and falsy is None:
                        falsy = cell_text(c)
        label = label and kind != "bool"
        discrete = kind == "numeric" and len({*numbers}) <= 12 and all(n == n.to_integral_value() for n in numbers)
        out = _Col(col, col["name"], parts, True, label, kind, numbers, tokens, years, months, quarters, discrete,
                   truthy, falsy, _header_units(" ".join(parts)))
        return out

    @property
    def structure(self) -> dict:
        return {"year": bool(self.years), "month": bool(self.months), "quarter": bool(self.quarters)}


# --- document affinity (the file name states a month / year) --------------------------------------------------------------
_NUM_DATE = re.compile(r"(?<!\d)((?:19|20)\d{2})[_\-. ]?(0[1-9]|1[0-2])(?!\d)")
_NAME_MONTH_YEAR = re.compile(rf"(?<![a-z])({_MONTH_WORD})[\s_\-.,]*((?:19|20)\d{{2}})(?!\d)", re.IGNORECASE)
_NAME_YEAR_MONTH = re.compile(rf"(?<!\d)((?:19|20)\d{{2}})[\s_\-.,]*({_MONTH_WORD})(?![a-z])", re.IGNORECASE)
_BARE_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")


def file_dates(name: str) -> list[tuple[str, str | None]]:
    """``(year, month abbreviation or None)`` stated by a file name: YYYY_MM, YYYY-MM, YYYYMM, month name + year (either
    order, any case), or a bare year. Empty when the name states no date."""
    stem = re.sub(r"\.[A-Za-z0-9]{1,5}$", "", name)
    found: list[tuple[str, str | None]] = []
    taken: list[tuple[int, int]] = []
    for m in _NUM_DATE.finditer(stem):
        found.append((m.group(1), _MONTH_ORDER[int(m.group(2)) - 1]))
        taken.append(m.span())
    for m in _NAME_MONTH_YEAR.finditer(stem):
        found.append((m.group(2), _MONTHS[m.group(1).lower()]))
        taken.append(m.span())
    for m in _NAME_YEAR_MONTH.finditer(stem):
        if not any(a < m.end() and m.start() < b for a, b in taken):
            found.append((m.group(1), _MONTHS[m.group(2).lower()]))
            taken.append(m.span())
    for m in _BARE_YEAR.finditer(stem):
        if not any(a < m.end() and m.start() < b for a, b in taken):
            found.append((m.group(1), None))
    return found


def document_affinity(periods: Iterable[Period], name: str) -> float:
    """+W_DOC when the file name states the month/year the question names the document by, -W_DOC when it states a
    different one, 0 when it states no date (or none comparable). A bare-year file name only compares years."""
    stated = file_dates(name)
    if not stated:
        return 0.0
    verdicts = []
    for p in periods:
        if p.kind == "month_year":
            hit = any(y == p.year and m == p.month for y, m in stated)
            soft = any(y == p.year and m is None for y, m in stated)
        elif p.kind == "year":
            hit = any(y == p.year for y, _ in stated)
            soft = False
        elif p.kind == "month":
            hit = any(m == p.month for _, m in stated)
            soft = not any(m is not None for _, m in stated)
        else:
            continue
        verdicts.append(1 if hit else 0 if soft else -1)
    if not verdicts or -1 in verdicts:
        return -W_DOC if verdicts else 0.0
    return W_DOC if 1 in verdicts else 0.0


def _is_period_part(part: str) -> bool:
    """A header part that only states a period ("2024", "Jan.", "May r", "Q1 2024")."""
    rest = re.sub(rf"\b(?:{_MONTH_WORD})\b\.?|\b(?:19|20)\d{{2}}\b|\bQ[1-4]\b|\bYear\b|\b[a-z]\b|[\s/,.]+", "", part, flags=re.IGNORECASE)
    return not rest


# --- links and items ----------------------------------------------------------------------------------------------
@dataclass
class _Item:
    kind: str  # value | in | bool | discrete | threshold
    column: _Col
    filt: Filter
    span: frozenset  # word positions of the question it consumes
    start: int       # character position, for ordering
    tokens: frozenset = frozenset()
    spec: int = 0
    texts: tuple[str, ...] = ()  # value strings (with parents) to read periods from
    compat: str = ""
    path: tuple = ()
    values: tuple = ()

    @property
    def key(self) -> tuple:
        f = self.filt
        return (self.column.col["id"], f.op, f.value, tuple(f.values or ()))


def _links(view: _View, cons: Constraints, qwords: list[tuple[str, int, int]]) -> tuple[list[_Item], dict]:
    items: list[_Item] = []
    longest = max((len(k) for k in view.values), default=0)
    hits: list[tuple[int, int, tuple]] = []
    for size in range(min(longest, 8), 0, -1):
        for i in range(len(qwords) - size + 1):
            key = tuple(w for w, _, _ in qwords[i:i + size])
            if key in view.values:
                hits.append((i, i + size, key))
    hits.sort(key=lambda h: (-(h[1] - h[0]), h[0]))
    taken: set[tuple[int, int]] = set()
    kept = []
    for i, j, key in hits:  # a value inside a longer matched value is not a separate binding
        if any(a <= i and j <= b and (a, b) != (i, j) for a, b in taken):
            continue
        taken.add((i, j))
        kept.append((i, j, key))
    for i, j, key in kept:
        options = view.values[key]
        by_text: dict = {}
        for col, text, path in options:
            by_text.setdefault((col.col["id"], text), (col, text, set()))[2].add(path)
        span = frozenset(range(i, j))
        for col, text, paths in by_text.values():
            usable = [p for p in paths if p] if len(paths) > 1 and col.label else [()]
            forms = [(p, " / ".join((*p, text)) if p else text) for p in sorted(usable)] if usable != [()] else [((), text)]
            for path, value in forms:
                ptokens = frozenset(t for part in path for t in _canon(part) if t not in _STOP)
                items.append(_Item("value", col, Filter(column=col.name, op="eq", value=value), span, qwords[i][1],
                                   frozenset(key) | ptokens, len(key), (value,), path=path))
    # typed rules: boolean column named in the question; small discrete numeric column with a number beside its name
    qtokens = [w for w, _, _ in qwords]
    for col in view.cols:
        names = [t for t, _ in col.tokens]
        for pos, word in enumerate(qtokens):
            if not names or not _hit(word, names) or any(pos in it.span for it in items):
                continue
            if col.kind == "bool" and col.truthy is not None and col.falsy is not None:
                text = col.falsy if cons.negated else col.truthy
                items.append(_Item("bool", col, Filter(column=col.name, op="eq", value=text), frozenset({pos}), qwords[pos][1],
                                   frozenset({word}), 1))
                break
            if col.discrete:
                for near in (pos - 1, pos + 1):
                    if 0 <= near < len(qwords) and qtokens[near].isdigit() and not any(near in it.span for it in items):
                        items.append(_Item("discrete", col, Filter(column=col.name, op="eq", value=qtokens[near]),
                                           frozenset({pos, near}), qwords[min(pos, near)][1], frozenset({word}), 1))
                        break
    for th in cons.thresholds:
        lead = {i for i, (_, a, _) in enumerate(qwords) if th.start <= a < th.start + len(th.raw)}
        for col in view.cols:
            if not col.numeric or col.label or col.kind == "bool" or not col.numbers:
                continue
            low, high = min(col.numbers), max(col.numbers)
            spread = (high - low) or Decimal(1)
            if low <= th.number <= high:
                compat = "inside"
            elif low - spread <= th.number <= high + spread:
                compat = "near"
            else:
                compat = "outside"
            items.append(_Item("threshold", col, Filter(column=col.name, op=th.op, value=format(th.number.normalize(), "f")),
                               frozenset(lead), th.start, frozenset({th.link, th.unit} - {""}), 0, compat=compat))
    # `in`: every value of one column (same parents) named in the question, for sums and counts over several rows
    groups: dict = {}
    for it in items:
        if it.kind == "value" and (it.column.label or len(_rows(view, (it,), False) or []) == 1):
            groups.setdefault((it.column.col["id"], it.path), []).append(it)
    for (_, path), group in groups.items():
        group = sorted(group, key=lambda g: g.start)
        distinct = [g for n, g in enumerate(group) if all(g.span.isdisjoint(o.span) for o in group[:n])]
        if 2 <= len(distinct) <= 12 and len({g.filt.value for g in distinct}) == len(distinct):
            first = distinct[0]
            items.append(_Item("in", first.column, Filter(column=first.column.name, op="in", values=[g.filt.value for g in distinct]),
                               frozenset().union(*(g.span for g in distinct)), first.start,
                               frozenset().union(*(g.tokens for g in distinct)), sum(g.spec for g in distinct),
                               tuple(v for g in distinct for v in g.texts), path=path, values=tuple(distinct)))
    items.sort(key=lambda it: (-it.spec, it.start))
    return items[:MAX_ITEMS * 2], {}


def _column_link(col: _Col, qtokens: Iterable[str], idf: Callable[[str], float], extra: Iterable[str] = ()) -> float:
    qs = list(qtokens)
    extras = set(extra)
    total = 0.0
    for token, weight in col.tokens:
        if _hit(token, qs) or any(_hit(token, _SYNONYMS.get(e, ())) or _same(token, e) for e in extras):
            total += idf(token) * weight
    return total


# --- evaluation -----------------------------------------------------------------------------------------------------
def _rows(view: _View, items: tuple[_Item, ...], strict: bool) -> list[dict] | Refusal:
    key = (tuple(sorted(it.key for it in items)), strict)
    if key not in view.cache:
        try:
            view.cache[key] = _matching(view.ctx, [it.filt for it in items], every_row_must_be_decided=strict) if items else list(view.table["rows"])
        except Refusal as refusal:
            view.cache[key] = refusal
    return view.cache[key]


def _subsets(items: list[_Item]) -> Iterable[tuple[_Item, ...]]:
    pool = items[:MAX_ITEMS]

    def grow(start: int, chosen: tuple[_Item, ...]):
        yield chosen
        if len(chosen) >= MAX_FILTERS:
            return
        for index in range(start, len(pool)):
            item = pool[index]
            if any(not item.span.isdisjoint(c.span) or (c.column.col["id"] == item.column.col["id"] and not (
                    c.kind == "threshold" and item.kind == "threshold" and c.filt.op != item.filt.op)) for c in chosen):
                continue
            yield from grow(index + 1, (*chosen, item))

    yield from grow(0, ())


# --- programs -----------------------------------------------------------------------------------------------------
@dataclass
class _Prog:
    view: _View
    op: str
    sides: list[tuple[_Item, ...]]  # one filter set, or two for difference / compare
    targets: list[_Col]
    flip: bool = False
    refusal: str | None = None  # the engine is predicted to refuse this program (kept, so it is refused honestly)
    scan: RowScan | None = None  # op "row_scan": the plan to run (targets are its columns, in order)


def _unit_clash(a: _Col, b: _Col) -> bool:
    ua, ub = a.unit, b.unit
    return bool(any(ua) and any(ub) and ua != ub)


def _units_incompatible(a: _Col, b: _Col) -> bool:
    """Two measures a difference would subtract must state the same units; one stated and one missing is not enough."""
    ua, ub = units_in(a.parts), units_in(b.parts)
    return bool(ua) != bool(ub) or ua != ub


def _direction(question: str, first: int, second: int) -> bool:
    """True when the question's own wording ("from X to Y") makes the later-mentioned side the left operand."""
    low = question.lower()
    m = re.search(r"\bfrom\b", low)
    if not m:
        return False
    to = re.search(r"\b(?:to|until|through)\b", low[m.end():])
    return bool(to) and m.start() < first < m.end() + to.start() < second


def _plan(prog: _Prog) -> Plan | RowScan:
    if prog.scan is not None:
        return prog.scan
    table = prog.view.table["id"]
    f = [[it.filt for it in side] for side in prog.sides]
    if prog.op in ("difference", "compare"):
        left, right = (0, 1) if not prog.flip else (1, 0)
        return Pairwise(table=table, operation=prog.op, left=Side(filters=f[left], column=prog.targets[left].name),
                        right=Side(filters=f[right], column=prog.targets[right].name))
    if prog.op == "lookup":
        return Lookup(table=table, operation="lookup", filters=f[0], columns=[prog.targets[0].name])
    if prog.op == "count":
        return Count(table=table, operation="count", filters=f[0])
    return Aggregate(table=table, operation=prog.op, column=prog.targets[0].name, filters=f[0])


def _signature(prog: _Prog) -> str:
    if prog.scan is not None:
        side = ";".join(sorted(f"{it.column.name}|{it.filt.op}|{' '.join(_canon(it.filt.value or ''))}" for it in prog.sides[0]))
        return (f"row_scan#{prog.view.ordinal}#{side}#" + ",".join(t.name for t in prog.targets)
                + f"|{prog.scan.op}{format(prog.scan.number.normalize(), 'f')}")
    def side(items: tuple[_Item, ...]) -> str:
        return ";".join(sorted(f"{it.column.name}|{it.filt.op}|{'+'.join(sorted(_canon(v) and ' '.join(_canon(v)) for v in it.filt.texts))}" for it in items))
    ordered = prog.sides if not prog.flip else prog.sides[::-1]
    targets = ",".join(t.name for t in (prog.targets if not prog.flip else prog.targets[::-1]))
    return f"{prog.op}#{prog.view.ordinal}#" + "&&".join(side(s) for s in ordered) + f"#{targets}"


def _alias_hit(view: _View, token: str, pool: Iterable[str]) -> bool:
    """A question word is explained by the table's own alias: the acronym through its expansion words, or the
    expansion words through the acronym (both read from the table's definitions, never built in)."""
    pool = set(pool)
    if _hit(token, pool):
        return True
    expansion = view.alias_canon.get(token)
    if expansion and all(_hit(w, pool) for w in expansion):
        return True
    return any(token in words and _hit(acr, pool) for acr, words in view.alias_canon.items())


def _row_paths(view: _View, side: tuple[_Item, ...]) -> set[tuple[str, ...]]:
    if not side:
        return set()
    rows = _rows(view, side, False)
    return set() if isinstance(rows, Refusal) else {_path(r) for r in rows if _path(r)}


class _Ranker:
    def __init__(self, cons: Constraints, idf: Callable[[str], float], variant: Variant = A0):
        self.cons = cons
        self.idf = idf
        self.variant = variant
        self.q = list(dict.fromkeys(cons.tokens))
        question = [cons.question]
        self.q_special = measure_qualifiers(question, strict=True) & SPECIAL_QUALIFIERS
        self.q_level = states_level(question) and not self.q_special
        self.q_percent = mentions_percent(question)

    def qualifiers(self, prog: _Prog) -> tuple[list[frozenset[str]], list[frozenset[str]]]:
        """Per side: qualifier set and unit words of the measure, read from header parts, the bound rows' section path
        and, only when those say nothing, the table's caption and preamble."""
        view, out, units = prog.view, [], []
        for side, target in zip(prog.sides, prog.targets, strict=False):
            paths = [part for path in sorted(_row_paths(view, side)) for part in path]
            found = measure_qualifiers([*target.parts, *paths])
            context = [*view.context_lines, *view.preamble_lines]
            if found == {"level"}:
                wider = measure_qualifiers(context)
                found = wider if wider != {"level"} else found
            out.append(found)
            units.append(units_in([*target.parts, *paths]) or units_in(context))
        return out, units

    def qualifier_check(self, prog: _Prog) -> tuple[str | None, dict]:
        if not prog.targets:
            return None, {}
        sets, units = self.qualifiers(prog)
        hard = self.q_special & {"change", "percent_change", "index"}
        if len(sets) == 2 and prog.targets[0] is not prog.targets[1] and \
                (sets[0] & SPECIAL_QUALIFIERS) != (sets[1] & SPECIAL_QUALIFIERS):
            return "measure_qualifier", {}
        found = frozenset().union(*sets)
        movers = found & {"change", "percent_change", "index"}
        effective = found | ({"change"} if prog.op == "difference" else set())
        if hard and not hard <= effective:
            return "measure_qualifier", {}
        if not hard and self.q_level and movers:
            return "measure_qualifier", {}
        unmentioned = movers - self.q_special - ({"percent_change"} if self.q_percent else set())
        return None, {"qualifiers": sorted(found), "unmentioned_qualifiers": len(unmentioned) if not hard else 0,
                      "units": sorted(frozenset().union(*units))}

    def weight(self, tokens: Iterable[str]) -> float:
        return sum(self.idf(t) for t in tokens)

    def bind_check(self, prog: _Prog, rej: Counter) -> tuple[dict, str | None]:
        """Hard constraints that need the whole program; returns (period info, rejection reason)."""
        view, cons = prog.view, self.cons
        items = [it for side in prog.sides for it in side]
        bound = {t for it in items for t in it.tokens} | view.name_tokens
        bound |= {t for c in (*prog.targets, *(it.column for it in items)) for t, _ in c.tokens}
        if self.variant.aliases:
            bound |= {t for side in prog.sides for path in _row_paths(view, side) for part in path for t in _canon(part)}
        for entity in cons.entities:
            tokens = [w for w, _, _ in _words(entity) if w not in _STOP]
            if tokens and not all(_alias_hit(view, t, bound) if self.variant.aliases else _hit(t, bound) for t in tokens):
                return {}, "entity_unbound"
        if prog.scan is not None:  # the periods are the contiguous range of columns the program was built from
            extra = {"periods_bound": len(cons.periods)}
            if self.variant.qualifiers:
                reason, more = self.qualifier_check(prog)
                if reason:
                    return {}, reason
                extra.update(more)
            return extra, None
        infos = []
        for side, target in zip(prog.sides, prog.targets or [None] * len(prog.sides), strict=False):
            texts = [v for it in side for v in it.texts] + (list(target.parts) if target else [])
            info = _pinfo(texts)
            if self.variant.year_propagation and target is not None:
                info = (info[0] | target.years, info[1], info[2])
            infos.append((*info, texts))
        if not prog.targets:
            infos = [(*_pinfo([v for it in items for v in it.texts]), [v for it in items for v in it.texts])]
        if len(infos) == 2 and len(cons.periods) >= 2:  # the side mentioned first states the period mentioned first
            def states(info, p):
                return (not p.year or p.year in info[0]) and (not p.month or p.month in info[1]) and (not p.quarter or p.quarter in info[2])
            first = [n for n, p in enumerate(cons.periods) if p.kind != "date" and states(infos[0], p) and not states(infos[1], p)]
            second = [n for n, p in enumerate(cons.periods) if p.kind != "date" and states(infos[1], p) and not states(infos[0], p)]
            if first and second and min(first) > min(second):
                return {}, "period_order"
        got = 0
        for p in cons.periods:
            if p.kind == "date":
                ok = any(p.date and p.date in t for *_, texts in infos for t in texts)
            else:  # one side of the program states the whole period
                ok = any((not p.year or p.year in y) and (not p.month or p.month in m) and (not p.quarter or p.quarter in q)
                         for y, m, q, _ in infos)
            needs = (p.year and view.structure["year"]) or (p.month and view.structure["month"]) or (p.quarter and view.structure["quarter"])
            if ok:
                got += 1
            elif needs:
                return {}, "period_unbound"
        extra = {"periods_bound": got}
        if self.variant.qualifiers:
            reason, more = self.qualifier_check(prog)
            if reason:
                return {}, reason
            extra.update(more)
        return extra, None

    def score(self, prog: _Prog, extra: dict) -> tuple[float, dict, list[str]]:
        cons, view = self.cons, prog.view
        items = [it for side in prog.sides for it in side]
        used = [*prog.targets, *(it.column for it in items)]
        strong: set[str] = {t for it in items for t in it.tokens}
        for col in used:
            strong |= {q for q in self.q if any(_same(q, t) for t, _ in col.tokens)}
        for it in items:
            if it.kind == "threshold":
                strong |= {q for q in self.q if any(_same(q, w) or q in _SYNONYMS.get(w, ()) for w in it.tokens)}
        cue_op = "count" if prog.scan is not None else prog.op  # a row scan is a count over columns
        agree = cue_op in cons.operation_cues
        if cue_op in _CUES and agree:
            strong |= {q for q in self.q if q in _CUES[cue_op]}
        if prog.scan is not None:  # the range wording is what the scan implements
            strong |= {q for q in self.q if q in _RANGE_WORDS}
        side_parents: list[list[str]] = []
        if self.variant.qualifiers:  # the section path of the rows actually bound: its words count when the question said them
            for side in prog.sides:
                paths = _row_paths(view, side)
                if len(paths) == 1:
                    words = [t for part in next(iter(paths)) for t in _canon(part)
                             if t not in _STOP and not t.isdigit() and not t.startswith("m:")]
                    side_parents.append(words)
                    strong |= {q for q in self.q if _hit(q, words)}
        strong &= set(self.q)  # a value's parent words only count when the question said them
        weak = {q for q in self.q if _hit(q, view.name_tokens)} - strong
        total = self.weight(self.q) or 1.0
        coverage = (self.weight(strong) + NAME_SHARE * self.weight(weak)) / total
        ratios = []
        for col in prog.targets:
            full = sum(self.idf(t) * w for t, w in col.tokens)
            miss = sum(self.idf(t) * w for t, w in col.tokens if not _hit(t, self.q))
            ratios.append(miss / full if full else 0.0)
        penalty = sum(ratios) / len(ratios) if ratios else 0.0
        exact = sum(1 for it in items if it.kind in ("value", "in"))
        spec = sum(max(0, it.spec - 1) for it in items)
        cue = 0.0
        if cons.operation_cues:
            cue = W_CUE if agree else -W_CUE_MISS
        else:
            cue = W_CUE / 2 if prog.op == "lookup" else -W_CUE_MISS
        rng = 0.0
        for it in items:
            if it.kind == "threshold":
                rng += W_RANGE_IN if it.compat == "inside" else (-W_RANGE_OUT if it.compat == "outside" else 0.0)
        applied = {(it.filt.op, it.filt.value) for it in items if it.kind == "threshold"}
        if prog.scan is not None:
            applied.add((prog.scan.op, format(prog.scan.number.normalize(), "f")))
        missed = sum(1 for t in cons.thresholds if (t.op, format(t.number.normalize(), "f")) not in applied)
        rng -= W_THRESHOLD_MISS * missed
        asked_tables = set(re.findall(r"\btable\s+(\d+(?:\.\d+)?)", cons.question.lower()))
        table_no = 0.0
        if asked_tables & (view.doc_numbers | view.table_numbers):  # some table of this document is captioned with it
            table_no = W_TABLE_NO if asked_tables & view.table_numbers else -W_TABLE_NO
        shares = []
        for parents in (side_parents if self.variant.qualifiers else
                        [[t for t in _canon(" ".join(x for x in it.path if isinstance(x, str)))
                          if t not in _STOP and not t.isdigit() and not t.startswith("m:")] for it in items]):
            if parents:
                full = sum(self.idf(t) for t in parents)
                miss = sum(self.idf(t) for t in parents if not _hit(t, self.q))
                shares.append(miss / full if full else 0.0)
        parent_pen = sum(shares) / len(shares) if shares else 0.0
        features_extra: dict = {}
        score = (W_COVER * coverage - W_PENALTY * penalty + table_no - W_PARENT * parent_pen + W_EXACT * exact + W_SPEC * spec
                 + W_PERIOD * extra.get("periods_bound", 0) + cue + rng)
        if self.variant.qualifiers:
            score -= W_QUAL * extra.get("unmentioned_qualifiers", 0)
        if self.variant.doc_affinity and cons.document_periods:
            affinity = document_affinity(cons.document_periods, view.document)
            score += affinity
            features_extra["doc_affinity"] = affinity
        if self.variant.instruction_words:
            unexplained_share = self.weight(set(self.q) - strong - weak) / total
            score -= W_UNEXPLAINED * unexplained_share
            features_extra["unexplained_share"] = round(unexplained_share, 4)
        features = {
            "coverage": round(coverage, 4), "penalty": round(penalty, 4), "exact_bindings": exact, "specificity": spec,
            "periods_bound": extra.get("periods_bound", 0), "table_no": table_no, "parent_penalty": round(parent_pen, 4), "cue": cue, "range": rng, "thresholds_missed": missed, "operation": prog.op,
            "explained": sorted(strong), "name_explained": sorted(weak),
            "unexplained": sorted(set(self.q) - strong - weak), "filters": len(items),
            "targets": [t.name for t in prog.targets],
        }
        features.update(features_extra)
        if self.variant.qualifiers:
            features["qualifiers"] = extra.get("qualifiers", [])
            features["units"] = extra.get("units", [])
        if self.variant.year_propagation:
            features["year_provenance"] = [t.year_prov for t in prog.targets]
        if self.variant.captions and view.recovered:
            features["caption_provenance"] = "recovered"
        reasons = [f"explains {coverage:.0%} of the question's weighted terms", f"operation {prog.op} "
                   + ("agrees with" if agree else "is a default for") + f" cues {list(cons.operation_cues) or 'none'}"]
        reasons += [f"filter {it.column.name} {it.filt.op} {it.filt.shown}" for it in items]
        if penalty:
            reasons.append(f"measure header carries {penalty:.0%} words the question does not mention")
        return score, features, reasons


def _facts(prog: _Prog) -> dict:
    """What the program reads, for the semantic descriptor: measure header, rows, periods, table. Never the question."""
    view = prog.view
    measures: list[str] = []
    periods: list[str] = []
    for t in prog.targets[:2] if prog.scan is None else prog.targets[:1]:
        kept = [p for p in t.parts if not _is_period_part(p)] or list(t.parts)
        measures.append(" / ".join(kept))
    if prog.scan is not None:
        periods.append(f"{prog.scan.periods[0]} through {prog.scan.periods[-1]}")
    else:
        for t in prog.targets[:2]:
            when = sorted(t.years) + sorted(t.months) + sorted(t.quarters)
            if when:
                periods.append(" ".join(when))
    rows = [v for side in prog.sides for it in side for v in it.filt.texts]
    table = [view.document, view.table.get("sheet") or "", *view.context_lines[:2]]
    return {"measure": list(dict.fromkeys(measures)), "rows": rows, "periods": periods, "table": table}


# --- generation -----------------------------------------------------------------------------------------------------
def _enumerate(view: _View, cons: Constraints, qwords, ranker: _Ranker, rej: Counter) -> tuple[list[_Prog], dict]:
    items, _ = _links(view, cons, qwords)
    ambiguous = [it for it in items if not it.column.unique]
    if ambiguous:
        rej["ambiguous_column_name"] += len(ambiguous)  # the engine refuses a column name that is not unique
    items = [it for it in items if it.column.unique]
    idf = ranker.idf
    qtokens = ranker.q
    links = {c.col["id"]: _column_link(c, qtokens, idf, [t.link for t in cons.thresholds]) for c in view.cols}
    period_cols = {c.col["id"] for c in view.cols if any(
        (p.year and p.year in c.years) or (p.month and p.month in c.months) or (p.quarter and p.quarter in c.quarters)
        for p in cons.periods)}
    info = {"items": items, "links": links, "period_cols": period_cols}
    if view.variant.construction_fixes and cons.periods:
        # a column that states the question's period leads: otherwise equally linked period columns beyond the sixth are never tried
        key = lambda c: (c.col["id"] not in period_cols, -links[c.col["id"]])  # noqa: E731
    else:
        key = lambda c: -links[c.col["id"]]  # noqa: E731
    targets = sorted((c for c in view.cols if (links[c.col["id"]] > 0 or c.col["id"] in period_cols) and not c.label), key=key)[:6]
    # label columns can be targets too when the question names them (lookups of a label)
    targets += [c for c in view.cols if c.label and links[c.col["id"]] > 0][:2]
    progs: list[_Prog] = []
    if not targets and not items:
        return progs, info
    for chosen in _subsets(items):
        if len(progs) >= MAX_PROGRAMS:
            rej["budget"] += 1
            break
        used = {it.column.col["id"] for it in chosen}
        strict_rows = _rows(view, chosen, True)
        lax_rows = _rows(view, chosen, False)
        for op in _OPS:
            if op == "lookup" and not chosen:
                continue
            rows = lax_rows if op == "lookup" else strict_rows
            predicted = None
            if isinstance(rows, Refusal):
                predicted, rows = rows.code, None
            elif not rows:
                rej["no_row"] += 1
                continue
            if rows is not None and op == "lookup" and len(rows) > 1 and not any("block_origin" in c for c in view.table["columns"]):
                rej["ambiguous_row"] += 1
                continue
            if op == "count":
                progs.append(_Prog(view, op, [chosen], [], refusal=predicted))
                continue
            for col in targets:
                if col.col["id"] in used:
                    continue
                if not col.unique:
                    rej["ambiguous_column_name"] += 1
                    continue
                if op != "lookup" and (not col.numeric or col.label):
                    if op in _NUMERIC_OPS:
                        rej["non_numeric_target"] += 1
                    continue
                held = rows or []
                if rows is not None and op == "lookup" and len(rows) > 1:  # headings that change part way down: the row in the column's block
                    held = [r for r in rows if r.get("header_block", 0) == col.col.get("header_block", 0)]
                    if len(held) != 1:
                        rej["ambiguous_row"] += 1
                        continue
                soft = predicted
                if op != "lookup" and any(is_missing(_cell(r, col.col)) for r in held):
                    soft = soft or "missing_values"
                progs.append(_Prog(view, op, [chosen], [col], refusal=soft))
    if {"difference", "compare"} & set(cons.operation_cues):  # pairs of sides only make sense when the question compares
        progs += _pairs(view, cons, items, ranker, rej, qwords, targets)
    if view.variant.row_scan:
        progs += _rowscans(view, cons, items, rej)
    return progs, info


def _period_label(grain: str, key: int) -> str:
    return f"{key // 12}-{_MONTH_ORDER[key % 12]}" if grain == "month" else str(key)


def _rowscans(view: _View, cons: Constraints, items: list[_Item], rej: Counter) -> list[_Prog]:
    """Programs that count, in ONE row, the cells of a contiguous range of period columns of one measure that meet the
    question's threshold ("in how many of the months from X through Y was ... at least T")."""
    if len(cons.thresholds) != 1 or "count" not in cons.operation_cues or not _rowscan.wants_scan(cons.question, True):
        return []
    threshold = cons.thresholds[0]
    span = _rowscan.period_range(cons.question, list(cons.periods))
    if span is None:
        rej["range_unparsed"] += 1
        return []
    grain, low, high = span
    wanted = list(range(low, high + 1))
    if len(wanted) < 2 or len(wanted) > _rowscan.MAX_COLUMNS:
        rej["range_length"] += 1
        return []
    groups: dict = {}
    for c in view.cols:
        if not c.numeric or c.label or c.kind == "bool":
            continue
        key = _rowscan.column_key(grain, c.years, c.months, c.year)
        if key is not None:
            groups.setdefault((tuple(t for t, _ in c.tokens), repr(c.unit)), {}).setdefault(key, []).append(c)
    scans: list[list[_Col]] = []
    for by_key in groups.values():
        if not any(k in by_key for k in wanted):
            continue
        cols = [c for k in wanted for c in by_key.get(k, [])]
        if any(k not in by_key for k in wanted):
            rej["range_incomplete"] += 1
            continue
        if any(len(by_key[k]) != 1 for k in wanted):
            rej["range_ambiguous"] += 1
            continue
        if any(not c.unique for c in cols):
            rej["ambiguous_column_name"] += 1
            continue
        scans.append(cols)
    usable = [it for it in items if it.kind in ("value", "bool", "discrete")]
    progs: list[_Prog] = []
    for cols in scans:
        scan_ids = {c.col["id"] for c in cols}
        for chosen in _subsets([it for it in usable if it.column.col["id"] not in scan_ids]):
            if not chosen:
                continue
            rows = _rows(view, chosen, False)
            if isinstance(rows, Refusal):
                rej[f"refused_{rows.code}"] += 1
                continue
            if len(rows) != 1:
                rej["no_row" if not rows else "ambiguous_row"] += 1
                continue
            predicted = None
            for c in cols:
                cell = _cell(rows[0], c.col)
                if is_missing(cell):
                    predicted = "missing_values"
                    break
                if _number(cell) is None:
                    predicted = "malformed_values"
            plan = RowScan(view.table["id"], tuple(it.filt for it in chosen), tuple(c.name for c in cols), threshold.op,
                           threshold.number, tuple(_period_label(grain, k) for k in wanted))
            progs.append(_Prog(view, "row_scan", [chosen], cols, refusal=predicted, scan=plan))
    return progs


def _pairs(view: _View, cons: Constraints, items: list[_Item], ranker: _Ranker, rej: Counter, qwords, targets) -> list[_Prog]:
    out: list[_Prog] = []
    nums = [c for c in view.cols if c.numeric and not c.label and c.kind == "numeric"]
    singles = [it for it in items if it.kind != "in"]

    def one_row(side: tuple[_Item, ...]) -> dict | None:
        rows = _rows(view, side, False)
        if isinstance(rows, Refusal):
            rej[f"refused_{rows.code}"] += 1
            return None
        if len(rows) != 1:
            rej["no_row" if not rows else "ambiguous_row"] += 1
            return None
        return rows[0]

    def good(col: _Col, row: dict) -> bool:
        if not col.unique:
            rej["ambiguous_column_name"] += 1
            return False
        if is_missing(_cell(row, col.col)):
            rej["missing_values"] += 1
            return False
        return True

    # (B) same column, two rows named in the question
    values = [it for it in singles if it.kind == "value"]
    for a, b in itertools.combinations(sorted(values, key=lambda i: i.start), 2):
        if a.column.col["id"] != b.column.col["id"] or not a.span.isdisjoint(b.span):
            continue
        others = [it for it in singles if it.column.col["id"] != a.column.col["id"] and it.span.isdisjoint(a.span | b.span)]
        for extra in (c for c in _subsets(others) if len(c) <= 2):
            left, right = (a, *extra), (b, *extra)
            ra, rb = one_row(left), one_row(right)
            if ra is None or rb is None:
                continue
            for col in nums:
                if col.col["id"] in {it.column.col["id"] for it in (*left, *extra)} or not (good(col, ra) and good(col, rb)):
                    continue
                if ranker.q and _column_link(col, ranker.q, ranker.idf) <= 0:
                    continue
                flip = _direction(cons.question, a.start, b.start)
                for op in ("difference", "compare"):
                    out.append(_Prog(view, op, [left, right], [col, col], flip))
    # (A) same row, two period columns
    groups = [p for p in cons.periods if p.kind != "date"]
    for pa, pb in itertools.combinations(groups, 2):
        def covers(c: _Col, p: Period) -> bool:
            return bool((not p.year or p.year in c.years) and (not p.month or p.month in c.months)
                        and (not p.quarter or p.quarter in c.quarters) and (p.year or p.month or p.quarter))
        by_measure: dict = {}
        for c in nums:
            by_measure.setdefault(tuple(t for t, _ in c.tokens), []).append(c)
        for cols in by_measure.values():
            lefts = [c for c in cols if covers(c, pa)]
            rights = [c for c in cols if covers(c, pb)]
            if len(cols) > 1 and (len(lefts) == len(cols) or len(rights) == len(cols)):
                continue  # R4: a period every column of the measure states ("as of July 1") does not tell the sides apart
            for ca, cb in itertools.product(lefts, rights):
                if ca is cb or _unit_clash(ca, cb):
                    continue
                for chosen in _subsets(singles):
                    if not chosen:
                        continue
                    row = one_row(chosen)
                    if row is None or not (good(ca, row) and good(cb, row)):
                        continue
                    flip = _direction(cons.question, pa.start, pb.start)
                    for op in ("difference", "compare"):
                        out.append(_Prog(view, op, [chosen, chosen], [ca, cb], flip))
    return out


def generate(
    question: str, records: dict[str, dict], allowed: Iterable[str], *,
    context: Callable[[str, dict], tuple[str, ...]] | None = None, limit: int = 32,
    constraints: Constraints | None = None, named: Iterable[str] = (), retrieved: Iterable[str] = (),
    captions: Callable[[str, dict], tuple[str, ...]] | None = None, variant: Variant = A0,
) -> Generation:
    started = time.perf_counter()
    cons = constraints or extract_constraints(question, fixes=variant.construction_fixes,
                                              instruction_words=variant.instruction_words)
    allowed_set = set(allowed)
    named_set = set(named)
    hot = set(retrieved)
    rej: Counter = Counter()
    gen = Generation([], constraints=cons, variant=variant.name, semantic=variant.semantic)
    recover = captions if variant.captions else None
    qwords = _words(cons.question or question)
    # authorization first: a record outside `allowed` is never read
    visible = []
    for version_id in records:
        if version_id not in allowed_set:
            rej["unauthorized"] += 1
            continue
        visible.append(version_id)
    views: list[_View] = []
    for version_id in visible:
        record = records[version_id]
        for ordinal, table in enumerate(record["tables"]):
            if table.get("header_basis") == "none":
                rej["unreadable_table"] += 1
                continue
            views.append(_View(version_id, record, ordinal, variant=variant))
    if variant.aliases:  # an acronym one table of a document defines holds for its other tables; conflicting definitions are dropped
        for version_id in visible:
            mine = [v for v in views if v.version_id == version_id]
            pooled: dict = {}
            clash: set = set()
            for v in mine:
                for acr, expansion in v.aliases.items():
                    if pooled.setdefault(acr, expansion) != expansion:
                        clash.add(acr)
            shared = {a: e for a, e in pooled.items() if a not in clash}
            for v in mine:
                v.doc_aliases = shared
                v._build_aliases()
                v.token_set |= {t for k in v.values for t in k}
    gen.tables_considered = len(views)
    df: Counter = Counter()
    for v in views:
        df.update(v.token_set)
    n = max(len(views), 1)

    def idf(token: str) -> float:
        return 0.5 + math.log(1 + (n + 1) / (df.get(token, 0) + 1))

    qset = set(cons.tokens) | {f"m:{p.month}" for p in cons.periods if p.month} | {p.year for p in cons.periods if p.year}

    def table_score(v: _View) -> float:
        named = W_DOC if variant.doc_affinity and cons.document_periods and document_affinity(cons.document_periods, v.document) > 0 else 0.0
        return named + sum(idf(t) for t in qset if t in v.token_set or _hit(t, v.token_set))

    ranked = sorted(views, key=lambda v: -table_score(v))
    keep: list[_View] = []
    for v in ranked:
        pinned = v.version_id in named_set or any(p in hot for r in v.table["rows"] for p in r.get("passages", ()))
        if (len(keep) < MAX_TABLES and table_score(v) > 0) or pinned:
            keep.append(v)
    asked_numbers = set(re.findall(r"\btable\s+(\d+(?:\.\d+)?)", cons.question.lower()))
    if (context is not None or recover is not None) and asked_numbers:  # R2b: "Table N" pins the table captioned with N
        kept_docs = {v.version_id for v in keep}
        for v in ranked:
            if v in keep or v.version_id not in kept_docs:
                continue
            lines = [*(context(v.version_id, v.table) if context is not None else ()),
                     *(recover(v.version_id, v.table) if recover is not None else ())]
            if asked_numbers & {n for line in lines for n in re.findall(r"\btable\s+(\d+(?:\.\d+)?)", line.lower())}:
                keep.append(v)
    if context is not None or recover is not None:  # captions only for the shortlisted tables
        for v in keep:
            if context is not None:
                v.add_context(context(v.version_id, v.table))
            if recover is not None:
                v.add_context(recover(v.version_id, v.table), recovered=True)
    for v in keep:  # R2: the table numbers the document's shortlisted tables are captioned with
        v.doc_numbers = set().union(*(w.table_numbers for w in keep if w.version_id == v.version_id))
    ranker = _Ranker(cons, idf, variant)
    programs: list[_Prog] = []
    all_values: set = set()
    for v in keep:
        found, info = _enumerate(v, cons, qwords, ranker, rej)
        if info and (info["items"] or any(x > 0 for x in info["links"].values()) or info["period_cols"]):
            gen.tables_linked += 1
        programs += found
        for it in info.get("items", []):
            all_values |= it.tokens
    # what no table binds at all
    for entity in cons.entities:
        tokens = [w for w, _, _ in _words(entity) if w not in _STOP]
        bound_somewhere = any(
            tokens and all((_alias_hit(v, t, v.token_set) if variant.aliases else _hit(t, v.token_set)) for t in tokens)
            for v in keep)
        if tokens and not bound_somewhere:
            gen.unbound_entities.append(entity)
    for p in cons.periods:
        if p.kind == "date":
            continue
        if not any((not p.year or p.year in v.years) and (not p.month or p.month in v.months)
                   and (not p.quarter or p.quarter in v.quarters) for v in keep):
            gen.unbound_periods.append(p.raw)
    gen.seconds_generate = time.perf_counter() - started
    # ranking
    ranked_at = time.perf_counter()
    unique: dict = {}
    for prog in programs:
        reason = None
        if len(prog.sides) == 2 and prog.targets[0] is not prog.targets[1] and _unit_clash(*prog.targets):
            reason = "unit_mismatch"
        elif variant.qualifiers and len(prog.sides) == 2 and prog.targets[0] is not prog.targets[1] \
                and _units_incompatible(*prog.targets):
            reason = "unit_mismatch"
        extra: dict = {}
        if reason is None:
            extra, reason = ranker.bind_check(prog, rej)
        if reason is not None:
            rej[reason] += 1
            continue
        try:
            plan = _plan(prog)
        except ValueError:
            rej["invalid_plan"] += 1
            continue
        signature = _signature(prog)
        key = (prog.view.version_id, signature)
        if key in unique:
            continue
        score, features, reasons = ranker.score(prog, extra)
        features["predicted_refusal"] = prog.refusal
        features["order"] = "flipped (from X to Y)" if prog.flip else "as mentioned"
        unique[key] = Candidate(plan, prog.view.version_id, prog.view.table["id"], prog.view.document, signature,
                                round(score, 6), features, reasons, _facts(prog) if variant.semantic else {})
    cands = sorted(unique.values(), key=lambda c: (-c.score, c.signature))
    gen.considered = len(cands)
    gen.candidates = cands[:limit]
    gen.pruned = gen.considered - len(gen.candidates)
    gen.rejected = dict(rej)
    gen.seconds_rank = time.perf_counter() - ranked_at
    return gen


# --- selection ------------------------------------------------------------------------------------------------------
def _identity(c: Candidate) -> tuple:
    """What makes two candidates semantically the same program: columns and filter values, not the operation or
    the table ordinal."""
    parts = c.signature.split("#")
    return (c.version_id, parts[2], parts[3])


def _semantic_order(gen: Generation, embedder, min_score: float) -> tuple[list[Candidate], dict, dict]:
    """The candidates in their final order, each one's effective score, and the audit record.

    Only distinct programs at or above the lexical floor and within `SEM_WINDOW` of the best lexical score, at most K of
    them, are re-ranked; every other candidate keeps its lexical score and stays behind them."""
    cands = gen.candidates
    lexical = {id(c): c.score for c in cands}
    audit: dict = {"enabled": True}
    if embedder is None:
        audit["semantic_error"] = "no_embedder"
        return cands, lexical, audit
    pool: list[Candidate] = []
    seen: set = set()
    for c in cands:  # sorted by lexical score
        if c.score < min_score or c.score < cands[0].score - _semantic.SEM_WINDOW:
            break
        if _identity(c) in seen:
            continue
        seen.add(_identity(c))
        pool.append(c)
        if len(pool) == _semantic.K:
            break
    if len(pool) < 2:
        audit["skipped"] = "fewer than two distinct programs to discriminate"
        return cands, lexical, audit
    try:
        scored = _semantic.score_pool(gen.constraints.question if gen.constraints else "", pool, embedder)
    except Exception as exc:  # noqa: BLE001 - any embedder failure means: rank lexically, say so
        audit["semantic_error"] = f"{type(exc).__name__}: {exc}"
        return cands, lexical, audit
    blended = {id(c): c.score + add for c, add in zip(pool, scored["added"], strict=True)}
    ordered = sorted(pool, key=lambda c: (-blended[id(c)], -c.score, c.signature))
    in_pool = {id(c) for c in pool}
    rest = [c for c in cands if id(c) not in in_pool]
    effective = {**lexical, **blended}
    audit.update(
        k=len(pool), changed_top1=ordered[0] is not cands[0], embed_attempted=True,
        candidates=[{"signature": c.signature, "lexical": c.score, "cosine": round(cos, 6), "z": round(z, 4),
                     "blended": round(blended[id(c)], 6), "descriptor": text}
                    for c, cos, z, text in zip(pool, scored["cosines"], scored["z"], scored["descriptors"], strict=True)],
    )
    return [*ordered, *rest], effective, audit


def select(gen: Generation, *, min_score: float = MIN_SCORE, margin: float = MARGIN, embedder=None) -> Selection:
    if gen.tables_linked == 0 and not gen.candidates:
        return Selection("not_applicable", None, 0.0, "no authorized table has a column or value the question links to")
    if gen.unbound_entities:
        return Selection("unresolved", None, 0.0, "not found in any linked table: " + ", ".join(gen.unbound_entities))
    if gen.unbound_periods:
        return Selection("unresolved", None, 0.0, "period not found in any linked table: " + ", ".join(gen.unbound_periods))
    if not gen.candidates:
        return Selection("unresolved", None, 0.0, "no program over the linked tables satisfies every constraint")
    best = gen.candidates[0]
    if best.score < min_score:  # the floor is on the lexical score: the semantic term never rescues
        return Selection("unresolved", None, 0.0, f"the best program scores {best.score:.2f}, below {min_score:.2f}", None)
    order, effective, audit = gen.candidates, {id(c): c.score for c in gen.candidates}, {}
    if gen.semantic:
        lex_rival = next((c for c in order[1:] if _identity(c) != _identity(best)), None)
        if lex_rival is None or best.score - lex_rival.score >= margin:
            # DIR-02 safety rule: the semantic term only discriminates programs the lexical ranking could not separate; it
            # never overrides a lexical winner that already clears the margin (measured: it flipped a correct winner).
            audit = {"enabled": True, "skipped": "lexical ranking already decisive"}
        else:
            order, effective, audit = _semantic_order(gen, embedder, min_score)
    best = order[0]
    rival = next((c for c in order[1:] if _identity(c) != _identity(best)), None)
    gap = effective[id(best)] - effective[id(rival)] if rival else effective[id(best)]
    if rival is not None and gap < margin:
        return Selection("ambiguous", best, gap, f"two different programs score within {margin:.2f} of each other", rival, audit)
    return Selection("selected", best, gap, "one program clearly leads", rival, audit)


# --- the drop-in engine -----------------------------------------------------------------------------------------------
class CandidateEngine:
    def __init__(self, engine: TableEngine, *, limit: int = 32, min_score: float = MIN_SCORE, margin: float = MARGIN,
                 variant: Variant = A0, captions: Callable[[str, dict], tuple[str, ...]] | None = None, embedder=None):
        self._embedder = embedder
        self._variant = variant
        self._captions = captions
        self._engine = engine
        self._limit = limit
        self._min_score = min_score
        self._margin = margin

    def run(
        self, question: str, allowed_version_ids: Iterable[str], retrieved_chunk_ids: list[str] = (),
        named_version_ids: Iterable[str] = (),
    ) -> TableOutcome:
        allowed = set(allowed_version_ids)
        records = self._engine.records(allowed)  # the authorization boundary
        gen = generate(
            question, records, allowed, limit=self._limit, named=named_version_ids, retrieved=retrieved_chunk_ids,
            context=lambda version_id, table: self._engine.table_context(version_id, table, allowed),
            captions=self._captions, variant=self._variant,
        )
        counted = _CountingEmbedder(self._embedder) if self._embedder is not None else None
        chosen = select(gen, min_score=self._min_score, margin=self._margin, embedder=counted)
        info = {
            "considered": gen.considered, "final": len(gen.candidates), "pruned": gen.pruned, "rejected": gen.rejected,
            "top5": [[c.signature, c.score, c.features] for c in gen.candidates[:5]],
            "selected": chosen.candidate.signature if chosen.candidate else None, "margin": chosen.margin,
            "status": chosen.status, "reason": chosen.reason, "seconds_generate": gen.seconds_generate,
            "seconds_rank": gen.seconds_rank, "model_calls": 0, "unbound_entities": gen.unbound_entities,
            "unbound_periods": gen.unbound_periods,
            "variant": gen.variant, "embed_calls": counted.calls if counted else 0,
            "semantic": chosen.semantic, "semantic_error": chosen.semantic.get("semantic_error"),
        }
        record: dict = {"candidate_engine": info}
        if chosen.status == "not_applicable":
            return TableOutcome("not_applicable", record)
        best = chosen.candidate
        document = best.document if best else (gen.candidates[0].document if gen.candidates else None)
        if chosen.status != "selected":
            return self._limitation(record, document, _refusal_for(gen, chosen))
        if isinstance(best.plan, RowScan):
            try:
                text, scanned, evidence = _rowscan.run_scan(self._engine, best.plan, allowed, records)
            except Refusal as refusal:
                record["refusal"] = refusal.to_record()
                return self._limitation(record, document, refusal)
            return TableOutcome("answered", {**scanned, **record, "status": "answered"}, text, evidence, document=document)
        try:
            result = self._engine.execute(best.plan, allowed, records=records, question=question)
        except Refusal as refusal:
            record["refusal"] = refusal.to_record()
            return self._limitation(record, document, refusal)
        record = {**result.to_record(), **record, "status": "answered"}
        return TableOutcome("answered", record, _answer.render(result), result.evidence, document=document)

    @staticmethod
    def _limitation(record: dict, document: str | None, refusal: Refusal) -> TableOutcome:
        record.update(status="limitation", refusal=refusal.to_record())
        return TableOutcome("limitation", record, _answer.render_limitation(refusal, document), document=document)


class _CountingEmbedder:
    """Counts the embed calls made on behalf of one question (the audit record reports them)."""

    def __init__(self, inner):
        self._inner = inner
        self.calls = 0

    def embed_batch(self, texts: list[str]) -> list[list[float]]:
        self.calls += 1
        return self._inner.embed_batch(texts)


def _refusal_for(gen: Generation, chosen: Selection) -> Refusal:
    if gen.unbound_entities:
        return Refusal("entity_unresolved", "the request could not be bound to a unique table program: "
                       + chosen.reason + "; no other entity is substituted")
    if chosen.status == "ambiguous" and chosen.candidate and chosen.runner_up:
        a, b = chosen.candidate.features["targets"], chosen.runner_up.features["targets"]
        code = "ambiguous_column" if a != b else "ambiguous_row"
        return Refusal(code, "the request could not be bound to a unique table program (" + chosen.reason + ")")
    return Refusal("unsupported_filter", "the request could not be bound to a unique table program (" + chosen.reason + ")")
