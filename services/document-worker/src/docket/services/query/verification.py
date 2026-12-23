"""WP-2: deterministic verification of the SELECTION an answer made from cited tables.

``citation_audit`` establishes that a stated figure exists in a cited passage (existence), that it belongs to the question's entity
and period (binding) and, via ``derivation``, that a calculated figure recomputes (numerical derivation). None of that says the
answer picked the right cell. This module checks four selection mistakes over the markdown tables of the cited passages:

* ``extremum``: the question asks for the highest / lowest / most / least ... and the figure the answer gives is not the extremum of
  its column (over the whole column, over the rows of its own group, or over the rows the question names);
* ``ambiguous_referent``: the row label the question uses occurs under several groups of one table, the question names none of
  them and the answer gives one reading without the others;
* ``cell_unbound``: a stated figure sits in a table row whose label the claim and question never mention, or in a column whose
  heading names another period than the question asks about;
* ``unit_mismatch``: a currency is attached to a figure whose measure the question describes in non-monetary terms (a score, a
  count, a percentage).

Every check is conservative: it reports only when the table gives positive evidence of the mistake, and stays silent when the
table cannot be parsed or the question does not pin down the comparison. Pure functions over text, no model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation

_TOTAL_ROW = re.compile(r"(?i)\b(?:total|sub-?total|all|overall|grand|group|average|mean|median|sum)\b")
_CELL_NUM = re.compile(r"^[\s*_]*([-\u2212\u2013(]?)\s*[£$€]?\s*(\d[\d,]*(?:\.\d+)?)\s*(%|[A-Za-z]{0,3})?\)?[\s*_]*$")
_MONTHS = {m: m[:3] for m in "january february march april may june july august september october november december".split()}
_STOP = frozenset("what which who whom whose when where how why was were is are did does the and for from with that this those these "
                  "had has have its their his her than then into onto over under per each every any all".split())


@dataclass
class Row:
    label: str
    cells: list[str]
    values: list[Decimal | None]
    group: str = ""
    is_total: bool = False


@dataclass
class Table:
    header: list[str]
    rows: list[Row] = field(default_factory=list)
    caption: str = ""


def _num(cell: str) -> Decimal | None:
    m = _CELL_NUM.match(cell.replace("\u2212", "-"))
    if not m:
        return None
    try:
        v = Decimal(m.group(2).replace(",", ""))
    except InvalidOperation:
        return None
    return -v if m.group(1) in ("-", "\u2212", "\u2013", "(") else v


def parse_tables(text: str) -> list[Table]:
    """Markdown tables of a passage: header, rows with their group (the nearest preceding row that holds no figure) and values."""
    tables: list[Table] = []
    lines = text.splitlines()
    i = 0
    while i < len(lines):
        if lines[i].lstrip().startswith("|") and i + 1 < len(lines) and re.match(r"^\s*\|[\s:|-]+\|\s*$", lines[i + 1]):
            header = [c.strip().strip("*") for c in lines[i].strip().strip("|").split("|")]
            caption = next((lines[k].strip().strip("*# ") for k in range(i - 1, max(-1, i - 4), -1) if lines[k].strip() and not lines[k].lstrip().startswith("|")), "")
            table = Table(header, caption=caption)
            i += 2
            group = ""
            while i < len(lines) and lines[i].lstrip().startswith("|"):
                cells = [c.strip().strip("*").strip() for c in lines[i].strip().strip("|").split("|")]
                vals = [_num(c) for c in cells[1:]]
                if cells and cells[0] and not any(v is not None for v in vals) and all(not c for c in cells[1:]):
                    group = cells[0]
                elif cells and cells[0]:
                    table.rows.append(Row(cells[0], cells, [None, *vals], group, bool(_TOTAL_ROW.search(cells[0]))))
                i += 1
            tables.append(table)
            continue
        i += 1
    return tables


def _stem(w: str) -> str:
    w = _MONTHS.get(w, w)
    if len(w) > 4 and w.endswith("ies"):
        return w[:-3] + "y"
    if len(w) > 3 and w.endswith("s") and not w.endswith(("ss", "us", "is")):
        return w[:-1]
    return w


def tokens(text: str) -> set[str]:
    plain = re.sub(r"(?i)['\u2019]s\b", "", text.casefold())
    return {_stem(w) for w in re.findall(r"[a-z0-9]+", plain) if w not in _STOP and len(w) > 1}


def _fmt(v: Decimal) -> str:
    return format(v.normalize(), "f")


# "top of the band" and "the maximum" name a column or a limit, not a comparison across rows: only comparatives of rows count
_HIGH = re.compile(r"(?i)\b(?:highest|largest|biggest|greatest|most(?!\s+recent)|strongest|fastest|best[- ]performing)\b")
_LOW = re.compile(r"(?i)\b(?:lowest|smallest|least(?!\s+recent)|fewest|weakest|slowest|worst[- ]performing|poorest)\b")


def extremum_direction(question: str) -> str | None:
    hi, lo = bool(_HIGH.search(question)), bool(_LOW.search(question))
    if hi == lo:
        return None
    return "max" if hi else "min"


def check_extremum(question: str, stated: set[Decimal], passages: list[str]) -> dict | None:
    """The answer states a figure that sits in a cited table column but is not that column's extremum, where the question asks for
    one. Returns ``{"figure", "extremum", "label", "column", "direction"}`` or None."""
    direction = extremum_direction(question)
    if direction is None or not stated:
        return None
    q_tokens = tokens(question)
    verdicts: list[dict] = []
    for text in passages:
        for table in parse_tables(text):
            ncols = max((len(r.values) for r in table.rows), default=0)
            for c in range(1, ncols):
                col = [(r, r.values[c]) for r in table.rows if c < len(r.values) and r.values[c] is not None]
                body = [(r, v) for r, v in col if not r.is_total]
                if len(body) < 3:
                    continue
                held = [(r, v) for r, v in body if v in stated]
                if not held:
                    continue
                pick = max if direction == "max" else min
                overall = pick(v for _, v in body)
                for r, v in held:
                    peers = [pv for pr, pv in body if pr.group == r.group]
                    named = [pv for pr, pv in body if tokens(pr.label) & q_tokens and tokens(pr.label) <= q_tokens]
                    allowed = {overall, pick(peers)} | ({pick(named)} if named else set())
                    if v in allowed:
                        return None  # the figure is an extremum of a reading of the question: accepted
                    best = next(pr for pr, pv in body if pv == overall)
                    verdicts.append({"figure": _fmt(v), "extremum": _fmt(overall), "label": best.label[:60],
                                     "column": (table.header[c] if c < len(table.header) else "")[:60], "direction": direction})
    return verdicts[0] if verdicts else None


def check_ambiguous_referent(question: str, stated: set[Decimal], passages: list[str]) -> dict | None:
    """A row label the question uses occurs under several groups of one table, the question names none of those groups, and the
    answer states a value of only one of them. Returns the readings ``{"label", "readings": [(group, value)]}``."""
    q_tokens = tokens(question)
    for text in passages:
        for table in parse_tables(text):
            by_label: dict[str, list[Row]] = {}
            for r in table.rows:
                if not r.is_total and r.group:
                    by_label.setdefault(r.label.casefold(), []).append(r)
            for label, rows in by_label.items():
                lt = tokens(label)
                if len(rows) < 2 or not lt or not lt <= q_tokens:
                    continue
                groups = {r.group for r in rows}
                if len(groups) < 2 or any(tokens(g) & q_tokens for g in groups):
                    continue  # the question names a group: it selects one reading
                ncols = max(len(r.values) for r in rows)
                for c in range(1, ncols):
                    vals = [(r.group, r.values[c]) for r in rows if c < len(r.values) and r.values[c] is not None]
                    mine = [v for _, v in vals if v in stated]
                    if len(vals) >= 2 and mine and len({v for _, v in vals}) > 1 and len(mine) < 2:
                        header = table.header[c] if c < len(table.header) else ""
                        if q_tokens & tokens(header.split(" - ")[-1]) or not (q_tokens & {t for h in table.header[1:] for t in tokens(h.split(" - ")[-1])}):
                            return {"label": rows[0].label, "column": header[:60], "readings": [(g, _fmt(v)) for g, v in vals]}
    return None


_ORDINAL_Q = {"first": "q1", "second": "q2", "third": "q3", "fourth": "q4", "1st": "q1", "2nd": "q2", "3rd": "q3", "4th": "q4"}
_KIND = (("month", re.compile(r"^(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)$")), ("quarter", re.compile(r"^(?:q[1-4]|h[12])$")),
         ("year", re.compile(r"^(?:19|20)\d{2}$")))


def _periods(text: str) -> dict[str, set[str]]:
    """Period tokens of ``text`` by kind (month, quarter or half, year); ordinals ("second quarter") and FY prefixes normalised."""
    plain = text.casefold()
    plain = re.sub(r"\b(first|second|third|fourth|1st|2nd|3rd|4th)\s+quarter\b", lambda m: _ORDINAL_SUB[m.group(1)], plain)
    plain = re.sub(r"\b(first|second)\s+half\b", lambda m: "h1" if m.group(1) == "first" else "h2", plain)
    plain = re.sub(r"\bfy\s?((?:19|20)\d{2})\b", r"\1", plain)
    out: dict[str, set[str]] = {}
    for t in tokens(plain):
        for kind, pat in _KIND:
            if pat.match(t):
                out.setdefault(kind, set()).add(t)
    return out


_ORDINAL_SUB = _ORDINAL_Q


def _period_conflict(asked: dict[str, set[str]], held: dict[str, set[str]]) -> bool:
    """The heading names a period of a kind the question also names, and none of them is asked about."""
    return any(kind in held and asked[kind] and not (asked[kind] & held[kind]) for kind in asked)


def check_cell_binding(question: str, claim_text: str, d: Decimal, passages: list[str]) -> str | None:
    """A stated figure that only sits in cells of cited tables must sit in a row the claim or question names and a column whose
    heading does not name another period than the question asks about. Returns the reason, or None when it is bound (or when it
    is not found in a table row at all: that is the business of the other checks). Rows whose cells are shifted (an empty cell before
    the figure) and rows labelled by a bare number are not judged."""
    q_tokens = tokens(question) | tokens(claim_text)
    q_periods = _periods(question)
    found = False
    reasons: list[str] = []
    for text in passages:
        for table in parse_tables(text):
            for r in table.rows:
                for c, v in enumerate(r.values):
                    if v is None or v != d:
                        continue
                    found = True
                    if not re.search(r"[A-Za-z]", r.label) or any(not cell for cell in r.cells[1:c]):
                        return None
                    label_ok = bool(tokens(r.label) & q_tokens) or bool(tokens(r.group) & q_tokens)
                    header = table.header[c] if c < len(table.header) else ""
                    leaf = header.split(" - ")[-1]
                    period_ok = not _period_conflict(q_periods, _periods(leaf))
                    if label_ok and period_ok:
                        return None
                    reasons.append("row label not named by the question" if not label_ok else f"column {leaf[:30]!r} is another period than asked")
    return reasons[0] if found and reasons else None


_NON_MONEY = re.compile(r"(?i)\b(?:scores?|points?|ratings?|rank\w*|index|percent\w*|share|ratio|count|number of|headcount|how many|days|hours|"
                        r"emissions?|tonnes?|mwh|kwh|beds|admissions|speed|temperature|capacity|grade)\b")
_MONEY_WORD = re.compile(r"(?i)\b(?:cost|costs|price|prices|priced|fee|fees|revenue|sales|income|profit|loss|spend|spent|budget|salary|wage|wages|pay|paid|"
                         r"charge|charges|expenditure|turnover|dividend|debt|loan|worth|value|amount|money|gbp|usd|eur|pounds?|dollars?|euros?)\b")
_CURRENCY_IN_ANSWER = re.compile(r"(?:[£$€]\s?\d|\d[\d,.]*\s*(?:\*\*)?\s*(?:GBP|USD|EUR|JPY|CHF)\b|\b(?:GBP|USD|EUR|JPY|CHF)\s*\d)")


def check_unit_dimension(question: str, answer_lines: list[str], passages: list[str]) -> str | None:
    """A currency attached to a figure whose measure the question describes as a score, count, share or physical quantity, with no
    money word anywhere in the question, is a table-level unit applied to a column it does not describe."""
    if not _NON_MONEY.search(question) or _MONEY_WORD.search(question):
        return None
    for ln in answer_lines:
        if ln.lstrip().startswith(("Note:", "Computed by")):
            continue
        if _CURRENCY_IN_ANSWER.search(ln):
            return "a currency unit is attached to a figure the question describes as a non-monetary measure"
    return None


# --- scale words ------------------------------------------------------------------------------------------------------------

_SCALE_DECL = re.compile(r"(?i)(?:\(|\bin\s+|\b[a-z]{3}\s+|[£$€]\s?|')\s*(thousands?|millions?|billions?|000s?|m|mn|bn|k)\b\)?")
_SCALE_POWER = {"thousand": 3, "thousands": 3, "000": 3, "000s": 3, "k": 3, "million": 6, "millions": 6, "m": 6, "mn": 6,
                "billion": 9, "billions": 9, "bn": 9}


def declared_scale(text: str) -> int | None:
    """The scale a table caption / header declares ("(USD thousands)", "in millions", "GBP '000", "£m"): a power of ten, or None."""
    found = {_SCALE_POWER[m.group(1).casefold()] for m in _SCALE_DECL.finditer(text)}
    return found.pop() if len(found) == 1 else None


def check_scale_agreement(answer_lines: list[str], passages: list[str]) -> list[tuple[Decimal, int, set[int]]]:
    """A figure the answer gives with a scale word ("150 USD millions") that a cited passage prints at a different, declared scale
    (the table caption says thousands). Returns (figure, scale stated, scales the passages declare for it). Silent when any passage
    prints the figure with the stated scale, or prints it with no declared scale (unknown is never a mismatch)."""
    from docket.services.query import derivation

    stated: dict[Decimal, int] = {}
    for ln in answer_lines:
        if ln.lstrip().startswith(("Note:", "Computed by")):
            continue
        for o in derivation.occurrences(re.sub(r"\[[^\]]*#[^\]]*\]", " ", ln)):
            if o.scale is not None and not o.percent:
                stated.setdefault(o.value.normalize(), o.scale)
    if not stated:
        return []
    declared: dict[Decimal, set[int]] = {}
    unknown: set[Decimal] = set()
    for text in passages:
        in_table = {i for i, ln in enumerate(text.splitlines()) if ln.lstrip().startswith("|")}
        for table in parse_tables(text):
            scale = declared_scale(f"{table.caption} {' '.join(table.header)}")
            for row in table.rows:
                for v in row.values:
                    if v is not None and v.normalize() in stated:
                        (declared.setdefault(v.normalize(), set()).add(scale) if scale is not None else unknown.add(v.normalize()))
        prose = "\n".join(ln for i, ln in enumerate(text.splitlines()) if i not in in_table)
        for o in derivation.occurrences(prose):
            if o.value.normalize() in stated:
                (declared.setdefault(o.value.normalize(), set()).add(o.scale) if o.scale is not None else unknown.add(o.value.normalize()))
    out = []
    for v, s in stated.items():
        have = declared.get(v)
        if have and s not in have and v not in unknown:
            out.append((v, s, have))
    return out
