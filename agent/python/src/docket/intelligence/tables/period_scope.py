"""Deterministic expansion of multi-month period expressions into the table's own month columns, and a coverage check
that runs BEFORE any aggregation.

A question that asks for "the first half of the financial year", "Q3", "April to September" or "year to date through
October" asks for SEVERAL month columns. A planner that picks one of them answers a different question, and a sum over
that one column looks exactly like a correct answer. Code therefore reads the expression, maps it to calendar months,
maps those months to the table's columns, and reports either the exact column set or the reason it cannot:

* the fiscal calendar is used ONLY when the source states it (a printed "financial year ... April 2024 to March 2025"
  span in a heading or caption, or the file's own twelve-month span / quarter rows). It is never assumed;
* a quarter or half with no fiscal/calendar wording over a table whose fiscal calendar is stated is ambiguous, not
  guessed; over a table with no stated fiscal calendar it is the calendar one;
* a month the table has no column for makes the period uncovered: the caller refuses, it never substitutes one month for
  several and never sums the part it has as if it were the whole;
* a year the question names (or a relative period such as "the same period last year") must be one the table's own text
  establishes; otherwise it is uncovered;
* "year to date" needs an end ("through September"); with none it is unresolved (nothing is assumed about today's date).

Closed vocabularies and regular expressions only: no model, no clock. The result is a `Resolution`.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field, replace

from docket.intelligence.tables.periods import _MONTH, _NAMES, _NUMBER
from docket.intelligence.tables.units import cell_text, fold

_ORDINAL = {"first": 1, "1st": 1, "second": 2, "2nd": 2, "third": 3, "3rd": 3, "fourth": 4, "4th": 4, "last": 0}
_FISCAL_WORD = r"(?:financial|fiscal|budget(?:ary)?)\s+year"
_YEAR = r"(?:19|20)\d{2}"
_HALF = re.compile(r"(?<![a-z0-9])(?:(first|1st|second|2nd)\s+half|h([12]))(?![a-z0-9])", re.I)
_QUARTER = re.compile(r"(?<![a-z0-9])(?:(first|1st|second|2nd|third|3rd|fourth|4th)\s+quarter|(?:f?q)([1-4]))(?![a-z0-9])", re.I)
_RANGE = re.compile(
    rf"(?<![a-z])(?:from\s+|between\s+)?({_MONTH})\.?(?:\s+({_YEAR}))?\s*(?:\bto\b|\bthrough\b|\bthru\b|\buntil\b|\btill\b|-|\u2013|\u2014)\s*({_MONTH})\.?(?:\s+({_YEAR}))?(?![a-z])",
    re.I)
_BETWEEN = re.compile(rf"between\s+({_MONTH})\.?(?:\s+({_YEAR}))?\s+and\s+({_MONTH})\.?(?:\s+({_YEAR}))?(?![a-z])", re.I)
_YTD = re.compile(r"(?<![a-z])(?:year[\s-]+to[\s-]+date|ytd|so\s+far\s+this\s+year)(?![a-z])", re.I)
_THROUGH = re.compile(rf"(?:through|thru|until|till|up\s+to|as\s+of|to\s+(?:the\s+end\s+of\s+)?|end\s+of)\s+(?:the\s+end\s+of\s+)?({_MONTH})\.?(?:\s+({_YEAR}))?(?![a-z])", re.I)
_RELATIVE = re.compile(r"(?<![a-z])(?:the\s+)?(previous|prior|preceding|last|next|following)\s+(quarter|half|period)(?![a-z])", re.I)
_SAME_LAST_YEAR = re.compile(r"(?<![a-z])same\s+(?:period|quarter|half|months?)\b.{0,20}\b(?:last|previous|prior)\s+year", re.I)
_FISCAL_RE = re.compile(rf"(?<![a-z]){_FISCAL_WORD}|\bfy(?![a-z])\s*'?\d{{0,4}}|\bf[hq][1-4]\b|\bfiscal\b|\bfinancial\b", re.I)
_CALENDAR_RE = re.compile(r"(?<![a-z])calendar(?![a-z])", re.I)
_NWORDS = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12}
_N = r"(\d{1,2}|" + "|".join(_NWORDS) + r")"
_FIRSTN = re.compile(rf"(?<![a-z])(?:first|opening|initial)\s+{_N}\s+months?(?![a-z])", re.I)
_LASTN = re.compile(rf"(?<![a-z])(?:last|latest|past|recent|most\s+recent)\s+{_N}\s+months?(?![a-z])", re.I)
_ENDING = re.compile(rf"(?<![a-z])(?:the\s+)?(?:{_N}\s+months?|(half)[\s-]+year|(quarter))\s+(?:ending|ended|to|through|up\s+to)\s+(?:the\s+end\s+of\s+)?(?:\d{{1,2}}(?:st|nd|rd|th)?\s+)?({_MONTH})\.?(?:\s+\d{{1,2}},?)?(?:\s+({_YEAR}))?(?![a-z])", re.I)
_YEAR_ENDING = re.compile(rf"(?<![a-z])(?:financial\s+|fiscal\s+|accounting\s+)?(?:year|period)\s+(?:ending|ended)\s+(?:on\s+)?(?:the\s+)?(?:\d{{1,2}}(?:st|nd|rd|th)?\s+)?({_MONTH})\.?(?:\s+\d{{1,2}},?)?(?:\s+({_YEAR}))?(?![a-z\d])", re.I)
_FINAL_BLOCK = re.compile(r"(?<![a-z])(?:final|last)\s+(quarter|half)\s+of\s+(?:the\s+|that\s+)?(?:(?:financial|fiscal|budget(?:ary)?|calendar)\s+)?year(?![a-z])", re.I)
_FOLLOWED = re.compile(r"\(this follows the earlier question:\s*(.*)\)\s*$", re.S)
_FY_LABEL = re.compile(rf"(?<![a-z\d])({_YEAR})\s*[/\u2013-]\s*(\d{{4}}|\d{{2}})(?![\d])")


@dataclass(frozen=True)
class Spec:
    """What the question's words ask for, before any table is consulted."""
    kind: str                     # half | quarter | range | ytd | relative | firstn | ending
    text: str
    index: int | None = None      # which half (1-2) or quarter (1-4); None for a range
    months: tuple[int, ...] | None = None  # a range's own months, in order
    fiscal: bool | None = None    # True: fiscal/financial wording; False: "calendar ..."; None: unspecified
    year: int | None = None       # a calendar year (or the fiscal year's first calendar year) the question names
    end: int | None = None        # ytd / range end month
    shift: int = 0                # relative: +n / -n blocks
    same_months_last_year: bool = False
    fy_label: bool = False        # the question labels its year "FY2025" (a single-year label)


@dataclass
class Resolution:
    spec: Spec
    months: tuple[int, ...] = ()
    columns: list[dict] = field(default_factory=list)   # the table's columns for those months, in order
    start: int | None = None                            # the first month of the year the expression was read in
    problem: str | None = None                          # why the period cannot be covered
    code: str | None = None                             # refusal code the caller raises: incomplete_data | ambiguous_column
    fiscal_established: bool = False

    @property
    def names(self) -> list[str]:
        return [c["name"] for c in self.columns]

    def record(self) -> dict:
        return {"expression": self.spec.text, "kind": self.spec.kind, "months": list(self.months), "columns": self.names,
                "fiscal_calendar": self.fiscal_established, "problem": self.problem}


# ---------------------------------------------------------------------------------------------------------------- reading
def _fiscal_flag(text: str) -> bool | None:
    if _CALENDAR_RE.search(text):
        return False
    return True if (_FISCAL_RE.search(text) or _YEAR_ENDING.search(text)) else None


def _n(token: str) -> int:
    return int(token) if token.isdigit() else _NWORDS[token.casefold()]


def _year_in(text: str) -> int | None:
    ye = _YEAR_ENDING.search(text)
    if ye and ye.group(2):  # "the year ending 31 March 2025" is the year that STARTED in 2024 (the first calendar year)
        end = _NUMBER[ye.group(1).casefold().rstrip(".")]
        return int(ye.group(2)) - (0 if end == 12 else 1)
    fy = _FY_LABEL.search(text)
    if fy:
        return int(fy.group(1))
    years = re.findall(rf"(?<![\d/-])({_YEAR})(?![\d/-])", text)
    return int(years[0]) if len(set(years)) == 1 else None


def anchor_of(question: str) -> str | None:
    """The earlier question a kernel-resolved follow-up carries ("... (this follows the earlier question: X)"), if any."""
    found = _FOLLOWED.search(question)
    return found.group(1).strip() if found else None


def _strip_anchor(question: str) -> str:
    return _FOLLOWED.sub("", question).strip()


def requested(question: str) -> Spec | None:
    """The one multi-month period expression the question states, or None. Several different expressions in one question
    are left to the ordinary checks (None), never guessed between."""
    own = _strip_anchor(question)
    found: list[Spec] = []
    fiscal = _fiscal_flag(own)
    year = _year_in(own)
    for m in _HALF.finditer(own):
        word = (m.group(1) or ("first" if m.group(2) == "1" else "second")).casefold()
        found.append(Spec("half", m.group(0), index=_ORDINAL[word], fiscal=fiscal, year=year))
    for m in _QUARTER.finditer(own):
        word = m.group(1).casefold() if m.group(1) else None
        found.append(Spec("quarter", m.group(0), index=_ORDINAL[word] if word else int(m.group(2)), fiscal=fiscal if fiscal is not None else (True if re.match(r"fq\d", m.group(0), re.I) else None), year=year))
    ranges = [*_BETWEEN.finditer(own)]
    spans = [(m.start(), m.end()) for m in ranges]
    for m in _RANGE.finditer(own):
        if any(s <= m.start() < e for s, e in spans):
            continue
        ranges.append(m)
    for m in ranges:
        a, y1, b, y2 = (m.groups() + (None,) * 4)[:4]
        first, last = _NUMBER[a.casefold().rstrip(".")], _NUMBER[b.casefold().rstrip(".")]
        if first == last and not (y1 or y2):
            continue
        n = (last - first) % 12 + 1
        months = tuple((first - 1 + i) % 12 + 1 for i in range(n))
        if len(months) < 2:
            continue
        found.append(Spec("range", m.group(0).strip(), months=months, fiscal=fiscal, year=int(y1 or y2) if (y1 or y2) else year,
                          end=last))
    for m in _FIRSTN.finditer(own):
        n = _n(m.group(1))
        if 2 <= n <= 12:
            found.append(Spec("firstn", m.group(0), index=n, fiscal=fiscal, year=year))
        else:
            return None
    for m in _ENDING.finditer(own):
        n = 6 if m.group(2) else 3 if m.group(3) else _n(m.group(1))
        last = _NUMBER[m.group(4).casefold().rstrip(".")]
        if 2 <= n <= 12:
            months = tuple((last - n + i) % 12 + 1 for i in range(n))
            found.append(Spec("ending", m.group(0).strip(), months=months, fiscal=fiscal, year=int(m.group(5)) if m.group(5) else year, end=last, index=n))
        else:
            return None
    for m in _FINAL_BLOCK.finditer(own):
        which = m.group(1).casefold()
        found.append(Spec(which, m.group(0), index=4 if which == "quarter" else 2, fiscal=fiscal, year=year))
    if _LASTN.search(own):
        found.append(Spec("lastn", _LASTN.search(own).group(0), fiscal=fiscal, year=year))
    if _YTD.search(own):
        through = _THROUGH.search(own)
        found.append(Spec("ytd", _YTD.search(own).group(0), fiscal=fiscal, year=int(through.group(2)) if through and through.group(2) else year,
                          end=_NUMBER[through.group(1).casefold().rstrip(".")] if through else None))
    rel = _RELATIVE.search(own)
    if rel:
        word = (rel.group(1) or "").casefold()
        shift = -1 if word in ("previous", "prior", "preceding", "last") else 1
        found.append(Spec("relative", rel.group(0), shift=shift, fiscal=fiscal, year=year))
    elif _SAME_LAST_YEAR.search(own):
        found.append(Spec("relative", _SAME_LAST_YEAR.search(own).group(0), shift=-1, same_months_last_year=True, fiscal=fiscal, year=year))
    # A half/quarter label inside a range or ytd phrase is the same expression, not another one.
    kinds = {s.kind for s in found}
    if len(found) > 1:
        texts = {s.text.casefold() for s in found}
        if len(texts) > 1 and kinds != {"relative"}:
            return None
    if not found:
        return None
    return replace(found[0], fy_label=bool(_FY_SINGLE.search(own)))


# ---------------------------------------------------------------------------------------------------------------- the table
def _heading(column: dict) -> str:
    path = column.get("header_path") or []
    text = str(path[-1] or "") if path else str(column.get("name") or "")
    return text.rsplit(" / ", 1)[-1]


def _column_month(column: dict) -> int | None:
    text = fold(_heading(column)).strip().rstrip(".")
    text = re.sub(rf"\s*(?:{_YEAR})\s*$", "", text).strip().rstrip(".")
    return _NUMBER.get(text)


@dataclass
class Calendar:
    """What the table itself establishes: which month each column is, whether the fiscal calendar is stated, and which
    calendar year each column falls in when a span is printed."""
    by_month: dict[int, dict]
    fiscal_start: int | None = None
    start_year: int | None = None
    years: frozenset[int] = frozenset()    # calendar years the table's own text establishes (no span)
    order: dict[int, int] = field(default_factory=dict)   # month -> position among the table's columns
    fy_ends: frozenset[int] = frozenset()  # years the table's own text names as "FY2025" (a single label)

    month_years: dict[int, int] = field(default_factory=dict)  # a caption's "January to June 2025": only these months

    def year_of(self, month: int) -> int | None:
        if self.month_years:
            return self.month_years.get(month)
        if self.fiscal_start is not None and self.start_year is not None:
            return self.start_year + (1 if month < self.fiscal_start else 0)
        return next(iter(self.years)) if len(self.years) == 1 else None


_SPAN_TEXT = re.compile(
    rf"(?:{_FISCAL_WORD}|fy)\b[^|\n]{{0,60}}?({_MONTH})\.?\s+({_YEAR})\s*(?:to|-|\u2013|\u2014|through)\s*({_MONTH})\.?\s+({_YEAR})", re.I)
_SPAN_BARE = re.compile(rf"(?<![a-z])({_MONTH})\.?\s+({_YEAR})\s*(?:to|-|\u2013|\u2014|through)\s*({_MONTH})\.?\s+({_YEAR})(?![a-z\d])", re.I)


def _stated_span(texts: list[str]) -> tuple[int, int] | None:
    """(first month, first calendar year) of a printed twelve-month financial-year span, e.g. "financial year 2024/25: April
    2024 to March 2025". The two ends must be exactly twelve months apart; anything else is not a stated fiscal year."""
    spans = set()
    for text in texts:
        for rx in (_SPAN_TEXT, _SPAN_BARE):
            for m in rx.finditer(text):
                a, ya, b, yb = _NUMBER[m[1].casefold().rstrip(".")], int(m[2]), _NUMBER[m[3].casefold().rstrip(".")], int(m[4])
                if (a - 1 + 11) % 12 + 1 == b and (yb - ya) * 12 + (b - a) == 11:
                    spans.add((a, ya))
    return spans.pop() if len(spans) == 1 else None


_FY_SINGLE = re.compile(rf"(?<![a-z\d])fy\s*'?({_YEAR}|\d{{2}})(?![\d/-])", re.I)
_FISCAL_TOKEN = re.compile(rf"(?<![a-z]){_FISCAL_WORD}|\bfy\s*'?\d*|\bfiscal\b|\bfinancial\b", re.I)
_TWELVE = re.compile(rf"(?<![a-z])({_MONTH})\.?\s*(?:to|-|\u2013|\u2014|through)\s*({_MONTH})(?![a-z])", re.I)


def _stated_year_end(texts: list[str]) -> tuple[int, int | None] | None:
    """(first month, first calendar year or None) of a financial year the table says it covers by its END ("year ending 31
    March 2025") or by its twelve-month span in a fiscal-year caption ("FY2025, April-March"). Conflicting statements: None."""
    found: set[tuple[int, int | None]] = set()
    for text in texts:
        for m in _YEAR_ENDING.finditer(text):
            end = _NUMBER[m[1].casefold().rstrip(".")]
            start = end % 12 + 1
            found.add((start, (int(m[2]) - (0 if end == 12 else 1)) if m[2] else None))
        if _FISCAL_TOKEN.search(text):
            for m in _TWELVE.finditer(text):
                a, b = _NUMBER[m[1].casefold().rstrip(".")], _NUMBER[m[2].casefold().rstrip(".")]
                if a != b and (a - 2) % 12 + 1 == b:
                    found.add((a, None))
    firsts = {f[0] for f in found}
    if len(firsts) != 1:
        return None
    years = {f[1] for f in found if f[1] is not None}
    return firsts.pop(), (years.pop() if len(years) == 1 else None)


def calendar_for(table: dict, record: dict | None = None) -> Calendar | None:
    """The table's month columns and what it establishes about its calendar; None when it has fewer than two month columns."""
    by_month: dict[int, dict] = {}
    order: dict[int, int] = {}
    for position, column in enumerate(table.get("columns", [])[1:]):
        month = _column_month(column)
        if month is None:
            continue
        order[month] = position
        if month in by_month:
            return None  # two columns for one month (two years side by side, or actual and budget): not one calendar
        by_month[month] = column
    if len(by_month) < 2:
        return None
    texts = [" ".join([str(c.get("name") or ""), *(str(p) for p in (c.get("header_path") or []))]) for c in table.get("columns", [])]
    texts += [str(x) for x in table.get("caption_lines") or ()]
    span = _stated_span(texts)
    start, year = span if span else (None, None)
    if span is None:
        ended = _stated_year_end(texts)
        if ended:
            start, year = ended
            span = (start, year) if year is not None else None
    if start is None and record is not None:
        try:
            from docket.intelligence.tables.periods import _fiscal_start

            start = _fiscal_start(record)
        except Exception:  # noqa: BLE001 -- no fiscal calendar is established, which is the safe reading
            start = None
    years: frozenset[int] = frozenset()
    month_years: dict[int, int] = {}
    if span is None:
        try:
            from docket.intelligence.tables.periods import caption_interval

            month_years = caption_interval(table) or {}
        except Exception:  # noqa: BLE001
            month_years = {}
    if span is None and not month_years:
        try:
            from docket.intelligence.tables.periods import caption_years, coverage_year

            got = set(caption_years(table)) | (set(coverage_year(record, table)) if record is not None else set())
            years = frozenset(int(y) for y in got)
        except Exception:  # noqa: BLE001
            years = frozenset()
    ends = frozenset((int(y) if len(y) == 4 else 2000 + int(y)) for t in texts for y in _FY_SINGLE.findall(t))
    return Calendar(by_month, fiscal_start=start, start_year=year, years=years, order=order, fy_ends=ends,
                    month_years=month_years)


# ---------------------------------------------------------------------------------------------------------------- resolving
def _block(start: int, size: int, index: int) -> tuple[int, ...]:
    first = (start - 1 + size * (index - 1)) % 12
    return tuple((first + i) % 12 + 1 for i in range(size))


def resolve(question: str, table: dict, record: dict | None = None) -> Resolution | None:
    """None when the question states no multi-month expression or the table has no month columns to read it against."""
    spec = requested(question)
    if spec is None:
        return None
    cal = calendar_for(table, record)
    if cal is None:
        return None
    res = Resolution(spec, fiscal_established=cal.fiscal_start is not None)

    def fail(problem: str, code: str = "incomplete_data") -> Resolution:
        res.problem, res.code = problem, code
        return res

    if spec.kind == "lastn":
        return fail(f"{spec.text!r} is counted back from today's date, which nothing here assumes: name the months")
    if spec.kind == "relative":
        base = requested(anchor_of(question) or "")
        if base is None or base.kind == "relative":
            return fail(f"{spec.text!r} is relative to a period that the conversation did not establish")
        resolved = _resolve_spec(base, cal)
        if resolved.problem:
            return fail(f"{spec.text!r} follows {base.text!r}, which cannot be resolved: {resolved.problem}", resolved.code or "incomplete_data")
        months = resolved.months
        if spec.same_months_last_year or _SAME_LAST_YEAR.search(spec.text):
            if cal.year_of(months[0]) is None or not (cal.start_year or cal.years or cal.month_years):
                return fail(f"{spec.text!r}: the table does not establish which year it covers")
            return fail(f"{spec.text!r}: the table covers one year only, so the same months of another year are not in it")
        size = len(months)
        begin = resolved.start or 1
        offset = (months[0] - begin) % 12 + spec.shift * size
        if offset < 0 or offset + size > 12:
            return fail(f"{spec.text!r} falls in another year than the table covers")
        months = tuple((begin - 1 + offset + i) % 12 + 1 for i in range(size))
        res.months = months
    else:
        resolved = _resolve_spec(spec, cal)
        if resolved.problem:
            return fail(resolved.problem, resolved.code or "incomplete_data")
        res.months = resolved.months
    missing = [m for m in res.months if m not in cal.by_month]
    if missing:
        return fail("the table has no column for " + ", ".join(_NAMES[m - 1] for m in missing) + f", so {spec.text!r} is not fully covered")
    res.columns = [cal.by_month[m] for m in res.months]
    order = [cal.order[m] for m in res.months]
    if order != sorted(order):
        res.columns = []
        return fail(f"{spec.text!r} runs across the end of the table's year (its months are not in one run of the table's own columns), "
                    "and the table holds one year only")
    return res


def _resolve_spec(spec: Spec, cal: Calendar) -> Resolution:
    out = Resolution(spec, fiscal_established=cal.fiscal_start is not None)

    def fail(problem: str, code: str = "incomplete_data") -> Resolution:
        out.problem, out.code = problem, code
        return out

    if spec.kind in ("range", "ending"):
        out.months = spec.months or ()
        if spec.year is not None and not _year_ok(spec, out.months, cal):
            return fail(f"the table does not establish that {spec.text!r} falls in {spec.year}")
        return out
    start: int | None
    if spec.fiscal is True:
        if cal.fiscal_start is None:
            return fail(f"the source does not state its fiscal calendar, so {spec.text!r} cannot be placed in months")
        start = cal.fiscal_start
    elif spec.fiscal is False or cal.fiscal_start is None:
        start = 1
    else:
        return fail(f"{spec.text!r} could mean the calendar or the financial year (the table's year starts in {_NAMES[cal.fiscal_start - 1]}); "
                    "say which", "ambiguous_column")
    out.start = start
    if spec.kind == "ytd":
        if spec.end is None:
            return fail(f"{spec.text!r} needs an end month (\"through September\"): nothing is assumed about today's date")
        n = (spec.end - start) % 12 + 1
        out.months = tuple((start - 1 + i) % 12 + 1 for i in range(n))
    elif spec.kind == "half":
        out.months = _block(start, 6, spec.index or 1)
    elif spec.kind == "quarter":
        out.months = _block(start, 3, spec.index or 1)
    elif spec.kind == "firstn":
        out.months = tuple((start - 1 + i) % 12 + 1 for i in range(spec.index or 0))
    if spec.year is not None and not _year_ok(spec, out.months, cal, start):
        return fail(f"the table does not establish that {spec.text!r} falls in {spec.year}")
    return out


def _year_ok(spec: Spec, months: tuple[int, ...], cal: Calendar, start: int | None = None) -> bool:
    """A year the question names must be the one the table's own text establishes for every month asked."""
    if spec.fiscal and start not in (None, 1) and spec.year in cal.fy_ends and spec.fy_label:
        return True  # the question uses the table's own label for its financial year ("FY2025"): every month asked lies inside it
    for month in months:
        have = cal.year_of(month)
        if have is None:
            return False
        want = spec.year
        if spec.fiscal and cal.fiscal_start is not None and start is not None:
            want = spec.year + (1 if month < start else 0)
        if have != want:
            return False
    return True


# ---------------------------------------------------------------------------------------------------------------- the plan
def plan_names(plan) -> list[str]:
    cols = getattr(plan, "columns", None) or ([plan.column] if getattr(plan, "column", None) else [])
    return list(cols)


def same_columns(names: list[str], columns: list[dict]) -> bool:
    wanted = {fold(c["name"]) for c in columns}
    return {fold(n) for n in names} == wanted and len(set(map(fold, names))) == len(wanted)


_ROLLUP = re.compile(r"^(?:grand\s+|sub\s*|full\s+year\s+|annual\s+|year\s+)?(?:totals?|ytd|annual|full\s+year|year|fy\s*\d*|q[1-4]|h[12]|"
                     r"(?:first|second|third|fourth)\s+(?:quarter|half)|sum|average|avg|mean|all\s+months)\b", re.I)


def mixes_rollup_with_months(plan, table: dict) -> list[str]:
    """Names of roll-up columns (Total, Q1, H1, YTD, Annual) a plan reads TOGETHER with month columns: summing both counts the
    same money twice."""
    names = plan_names(plan)
    by_name = {fold(c["name"]): c for c in table.get("columns", [])[1:]}
    picked = [by_name[fold(n)] for n in names if fold(n) in by_name]
    if not any(_column_month(c) is not None for c in picked):
        return []
    return [c["name"] for c in picked if _column_month(c) is None and _ROLLUP.match(fold(_heading(c)).strip())]


def touches_months(plan, table: dict) -> bool:
    """Whether the plan reads month columns (the only plans a period expression can be checked against)."""
    names = plan_names(plan)
    month_names = set()
    for c in table.get("columns", [])[1:]:
        if _column_month(c) is not None:
            month_names |= {fold(_heading(c)), fold(c["name"])}
    return bool(names) and all(fold(n) in month_names for n in names)


def _named_apart(names: list[str], spec: Spec, question: str) -> bool:
    """Every month column the plan reads is named in the question outside the period expression itself."""
    rest = _strip_anchor(question).replace(spec.text, " ")
    said = {_NUMBER.get(w) for w in re.findall(r"[a-z]+", rest.casefold())}
    read = {_NUMBER.get(re.sub(rf"\s*(?:{_YEAR})\s*$", "", fold(n).rsplit(" / ", 1)[-1]).strip().rstrip(".")) for n in names}
    return None not in read and read <= said


def adjust(plan, resolution: Resolution, table: dict, question: str = ""):
    """(plan, note, problem). A sum or columns_sum whose columns are month columns but not exactly the period's becomes a
    columns_sum over exactly the period's; any other aggregate over month columns that does not cover the period is
    reported as a problem (never run on a part of the period). Plans that do not read month columns are left alone."""
    from docket.intelligence.tables.plan import Aggregate, ColumnsSum

    op = getattr(plan, "operation", None)
    if op in ("count", "difference", "compare"):
        return plan, None, None
    names = plan_names(plan)
    if not touches_months(plan, table):
        return plan, None, None
    if same_columns(names, resolution.columns):
        return plan, None, None
    if op in ("lookup", "filter", "select") and _named_apart(names, resolution.spec, question):
        return plan, None, None  # the question asks for that month's own figure, apart from the period it mentions
    if op in ("sum", "columns_sum") and len(resolution.columns) >= 2:
        widened = ColumnsSum(table=plan.table, operation="columns_sum", columns=resolution.names, filters=list(getattr(plan, "filters", []) or []))
        return widened, {"action": "sum_set_to_stated_period", "expression": resolution.spec.text, "from": names, "columns": resolution.names}, None
    return plan, None, (f"the plan covers {len(names)} of the {len(resolution.columns)} months of {resolution.spec.text!r} "
                        f"({', '.join(_heading(c) for c in resolution.columns)})")


# ---------------------------------------------------------------------------------------------------------------- the row side
def expected_month_sets(question: str, fiscal_start: int | None = None) -> list[set[int]] | None:
    """The month sets a multi-month expression of the question can mean, for a plan that lists month ROWS ("Jan, Feb, Mar").
    None when the question states no such expression or it cannot be placed (fiscal wording over an unknown fiscal calendar).
    An unqualified quarter or half over a known non-calendar fiscal year can mean either calendar: both sets are returned."""
    spec = requested(question)
    if spec is None or spec.kind not in ("half", "quarter", "firstn", "ending", "ytd"):
        return None
    if spec.kind == "ending":
        return [set(spec.months or ())]
    starts: list[int]
    if spec.fiscal is True:
        if fiscal_start is None:
            return None
        starts = [fiscal_start]
    elif spec.fiscal is False or fiscal_start in (None, 1):
        starts = [1]
    else:
        starts = [1, fiscal_start]
    sets = []
    for start in starts:
        if spec.kind == "ytd":
            if spec.end is None:
                return None
            months = tuple((start - 1 + i) % 12 + 1 for i in range((spec.end - start) % 12 + 1))
        elif spec.kind == "half":
            months = _block(start, 6, spec.index or 1)
        elif spec.kind == "quarter":
            months = _block(start, 3, spec.index or 1)
        else:
            months = tuple((start - 1 + i) % 12 + 1 for i in range(spec.index or 0))
        sets.append(set(months))
    return sets
