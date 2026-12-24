"""Count the cells of ONE row, across several period columns, that satisfy a numeric threshold (research module DIR-03).

"In how many of the months from X through Y was <measure row> at least T?" is not a row count: the row is fixed and the
columns are the months. The plan language has no such operation, so this module composes around the engine instead of
changing it:

* `RowScan` is a small plan-like value (table, filters that pick exactly one row, an ordered list of columns, a threshold);
* it is executed as an ordinary single-row `Lookup` over those columns, so the engine's own row matching, PDF
  verification and citation machinery produce the operands (every operand carries its chunk ids);
* the count is then taken here with `Decimal` over each operand's original text. A cell that is empty or not a number
  is a refusal (`missing_values` / `malformed_values`), never skipped: a skipped month would silently change the count.

No model is involved and nothing is estimated.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal
from typing import Any

from docket.intelligence.tables import answer as _answer
from docket.intelligence.tables.engine import MAX_CITED_PASSAGES, VERIFIED, OperationResult
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import MAX_COLUMNS, Filter, Lookup
from docket.intelligence.tables.units import parse_amount

_MONTH_ORDER = ("jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec")
_OPS = {
    "gt": (lambda a, b: a > b, "over"), "gte": (lambda a, b: a >= b, "at least"),
    "lt": (lambda a, b: a < b, "under"), "lte": (lambda a, b: a <= b, "at most"),
    "eq": (lambda a, b: a == b, "exactly"),
}
_RANGE = re.compile(r"\b(?:from|between)\b(?P<a>.*?)\b(?P<link>through|thru|to|until|and)\b(?P<b>.*)", re.IGNORECASE)
_HOW_MANY = re.compile(r"\bhow many\b|\bnumber of\b|\bcount\b", re.IGNORECASE)


@dataclass(frozen=True)
class RowScan:
    """One row (picked by value filters), several columns of one measure, one threshold applied to each cell."""
    table: str
    filters: tuple[Filter, ...]
    columns: tuple[str, ...]
    op: str                       # gt | gte | lt | lte | eq
    number: Decimal
    periods: tuple[str, ...] = ()  # the period each column states, for display
    operation: str = "row_scan"

    def lookup(self) -> Lookup:
        """The equivalent single-row plan the engine runs."""
        return Lookup(table=self.table, operation="lookup", filters=list(self.filters), columns=list(self.columns))

    def model_dump(self) -> dict:
        return {"table": self.table, "operation": self.operation, "filters": [f.model_dump(exclude_none=True) for f in self.filters],
                "columns": list(self.columns), "op": self.op, "number": format(self.number, "f"), "periods": list(self.periods)}


# --- question side ---------------------------------------------------------------------------------------------------
def wants_scan(question: str, has_threshold: bool) -> bool:
    """'how many' (or number of / count) plus a threshold plus a from..to / between..and range wording."""
    return bool(has_threshold and _HOW_MANY.search(question) and _RANGE.search(question))


def _month_index(month: str) -> int:
    return _MONTH_ORDER.index(month)


def period_range(question: str, periods: list) -> tuple[str, int, int] | None:
    """``(grain, low, high)`` from the two periods named by 'from X through/to/until Y' or 'between X and Y', or None.

    ``periods`` hold `kind, year, month, start` (candidates.Period). Grain ``month``: index year*12+month; grain ``year``:
    the year. A month without a year takes the other endpoint's year (wrapping a year back when it would run backwards).
    """
    m = _RANGE.search(question)
    if not m:
        return None
    first = [p for p in periods if m.start("a") <= p.start < m.end("a")]
    second = [p for p in periods if p.start >= m.start("b")]
    if len(first) != 1 or not second:
        return None
    a, b = first[0], second[0]
    if a.kind in ("month", "month_year") and b.kind in ("month", "month_year"):
        ya = int(a.year) if a.year else None
        yb = int(b.year) if b.year else None
        if ya is None and yb is None:
            return None
        ia, ib = _month_index(a.month), _month_index(b.month)
        if ya is None:
            ya = yb if ia <= ib else yb - 1
        if yb is None:
            yb = ya if ia <= ib else ya + 1
        low, high = ya * 12 + ia, yb * 12 + ib
        return ("month", low, high) if low <= high else None
    if a.kind == "year" and b.kind == "year":
        low, high = int(a.year), int(b.year)
        return ("year", low, high) if low <= high else None
    return None


def column_key(grain: str, years: set, months: set, year: str | None) -> int | None:
    """The period a column states, on the same scale as `period_range`; None when it does not state one exactly."""
    if grain == "month":
        resolved = year or (next(iter(years)) if len(years) == 1 else None)
        if len(months) != 1 or resolved is None:
            return None
        return int(resolved) * 12 + _month_index(next(iter(months)))
    if months or len(years) != 1:
        return None
    return int(next(iter(years)))


# --- execution ---------------------------------------------------------------------------------------------------------
@dataclass(frozen=True)
class ScanOutcome:
    count: int
    cells: list[dict]   # per column, in order: column, original, number, meets, chunk_ids


def count_cells(operands: list, plan: RowScan) -> ScanOutcome:
    """Apply the threshold to every column's cell; raises `Refusal` when any cell is empty, not a number or missing."""
    by_column: dict[str, list] = {}
    for operand in operands:
        by_column.setdefault(operand.column, []).append(operand)
    compare = _OPS[plan.op][0]
    cells: list[dict] = []
    for name in plan.columns:
        found = by_column.get(name, [])
        if len(found) != 1:
            raise Refusal("missing_values", f"{name} did not come back as exactly one value of the row")
        operand = found[0]
        if operand.original is None or not operand.original.strip():
            raise Refusal("missing_values", f"{name} is empty in this row; an empty month is not counted or skipped")
        parsed = parse_amount(operand.original)
        if parsed is None:
            raise Refusal("malformed_values", f"{name} holds {operand.original!r}, which is not a number")
        cells.append({"column": name, "original": operand.original, "number": parsed[0], "meets": bool(compare(parsed[0], plan.number)),
                      "chunk_ids": tuple(operand.chunk_ids)})
    return ScanOutcome(sum(1 for c in cells if c["meets"]), cells)


def render(result: OperationResult, plan: RowScan, outcome: ScanOutcome) -> str:
    labels = {e.chunk_id: e.citation_label for e in result.evidence}
    clean = _answer._clean
    lines: list[str] = []
    if result.verification != VERIFIED:
        word = "inferred" if result.verification == "inferred" else "not checked against the page"
        lines.append(f"Not verified ({word}); please check the cited page.")
    word = _OPS[plan.op][1]
    lines.append(f"Where {_answer._said(list(plan.filters))}, each of these {len(plan.columns)} values compared with "
                 f"{word} {format(plan.number.normalize(), 'f')}:")
    for cell in outcome.cells:
        found = list(dict.fromkeys(labels[c] for c in cell["chunk_ids"] if c in labels))
        if not found:
            raise Refusal("incomplete_data", f"{cell['column']} cannot be traced to a citable passage")
        lines.append(f"- {clean(cell['column'])}: {clean(cell['original'])} ({'meets' if cell['meets'] else 'does not meet'}) "
                     f"{' '.join(found[:MAX_CITED_PASSAGES])}")
    every = " ".join(dict.fromkeys(label for c in outcome.cells for i in c["chunk_ids"] if (label := labels.get(i))))
    lines.append(f"Count of columns {word} {format(plan.number.normalize(), 'f')}: {outcome.count} of {len(outcome.cells)} {every}")
    lines += [f"Note: {clean(n)}." for n in result.notes]
    document = clean(result.table["document"])
    sheet = f", sheet {clean(result.table['sheet'])}" if result.table.get("sheet") else ""
    footer = f"Computed by Docket from the table in {document}{sheet}."
    cited = {i for c in outcome.cells for i in c["chunk_ids"]}
    headings = sorted(e.citation_label for e in result.evidence if e.chunk_id not in cited)
    if headings:
        footer += " Column headings: " + " ".join(headings)
    lines.append(footer)
    return "\n".join(line.rstrip() for line in lines)


def run_scan(engine: Any, plan: RowScan, allowed: Any, records: dict) -> tuple[str, dict, list]:
    """``(answer text, record, evidence)``; raises `Refusal`. ``engine`` is the `TableEngine` (only `execute` is used)."""
    result = engine.execute(plan.lookup(), allowed, records=records)
    if len(result.row_ids) != 1:
        raise Refusal("ambiguous_row", f"{len(result.row_ids)} rows were read; a row scan needs exactly one")
    outcome = count_cells(result.operands, plan)
    text = render(result, plan, outcome)
    record = {**result.to_record(), "operation": "row_scan", "plan": plan.model_dump(), "result": str(outcome.count),
              "row_scan": {"op": plan.op, "threshold": format(plan.number, "f"), "count": outcome.count,
                           "cells": [{"column": c["column"], "original": c["original"], "number": format(c["number"], "f"),
                                      "meets": c["meets"], "chunk_ids": list(c["chunk_ids"])} for c in outcome.cells]}}
    return text, record, result.evidence


__all__ = ["MAX_COLUMNS", "RowScan", "ScanOutcome", "column_key", "count_cells", "period_range", "render", "run_scan", "wants_scan"]
