"""INT-06: does the executed plan cover the whole scope the question's own words claim?

A question that says "over all three years", "each year combined" or "across every region" asks for MORE than one column or
row. Code reads those scope words, finds the sibling period columns (or the distinct values of a row-label column) the table
actually offers, and reports the shortfall. Two uses: the requirement checklist downgrades an answer that covers less
(`requirements.check`), and a single-column ``sum`` whose question claims every period of the same sibling set is widened to
``columns_sum`` over exactly that set (`widen`), so no per-case wording is involved. Closed vocabularies only; no model.
"""

from __future__ import annotations

import re
from dataclasses import dataclass

from docket.services.tables.units import cell_text, fold

_NUMBER_WORDS = {"two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
                 "twelve": 12, "both": 2}
_UNIT_NOUN = r"(?:fiscal\s+|financial\s+|calendar\s+|budget\s+)?(?:years?|yrs?|periods?|quarters?|months?|terms?)"
_NUM = rf"(?:{'|'.join(_NUMBER_WORDS)}|\d{{1,2}})"
_COUNT = rf"{_NUM}(?:[\s-]+){_UNIT_NOUN}"
# "all three years", "across the three years", "both years", "all years", "every year", "each year combined", "three-year total"
_MULTI = re.compile(
    rf"\b(?:(?:all|across|over|throughout|for|in|of)\s+(?:the\s+|these\s+|those\s+|all\s+)*{_COUNT}"
    rf"|(?:all|both|across|throughout|over)\s+(?:of\s+)?(?:the\s+|these\s+|those\s+)?{_UNIT_NOUN}(?!\s+(?:ago|before|earlier))"
    rf"|(?:each|every)\s+{_UNIT_NOUN}\s+(?:combined|together|added|summed|in\s+total|put\s+together)"
    rf"|{_COUNT}\s+(?:total|combined|cumulative)"
    rf"|(?:the\s+)?(?:whole|entire|full)\s+(?:project\s+|contract\s+|programme\s+|program\s+|budget\s+)?(?:period|term|duration|horizon)"
    rf"|(?:over|across)\s+(?:the\s+)?(?:life|lifetime|duration)\s+of)",
    re.IGNORECASE)
_COUNT_ONLY = re.compile(rf"\b(?P<n>{_NUM})(?:[\s-]+){_UNIT_NOUN}\b", re.IGNORECASE)
# a period token in a column heading, removed to find the heading's stem
_TOKEN = re.compile(
    r"(?<![a-z0-9])(?:(?:year|yr|y|fy|fiscal year|q|quarter|period|term|phase)\s*[-_ ]?\s*\d{1,4}(?:[-/]\d{2,4})?|(?:19|20)\d{2}(?:[-/]\d{2,4})?|"
    r"(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?(?:\s+(?:19|20)\d{2})?)(?![a-z0-9])", re.IGNORECASE)


@dataclass(frozen=True)
class Shortfall:
    """What the question claims against what the plan covered."""
    kind: str  # "period" | "row"
    claimed: str  # the words of the question that claim the scope
    covered: int
    expected: int
    names: tuple[str, ...]  # the items the table offers in that scope

    @property
    def text(self) -> str:
        return f"{self.claimed!r} is covered ({self.covered} of {self.expected} {self.kind}s: {', '.join(self.names)})"


def _heading(column: dict) -> str:
    return str((column.get("header_path") or [column.get("name")])[-1] or column.get("name") or "")


def claim(question: str) -> tuple[str, int | None] | None:
    """The multi-period scope words in the question and the count they state (None: every period), or None when it makes
    no such claim."""
    found = _MULTI.search(question)
    if not found:
        return None
    count = None
    stated = _COUNT_ONLY.search(found.group(0)) or _COUNT_ONLY.search(question)
    if stated:
        word = stated.group("n").casefold()
        count = _NUMBER_WORDS.get(word) or (int(word) if word.isdigit() else None)
    elif re.search(r"\bboth\b", found.group(0), re.I):
        count = 2
    return found.group(0).strip(), count


def period_groups(table: dict) -> list[list[dict]]:
    """Sets of two or more columns whose headings differ only by a period token (Year 1/2/3, 2022/2023, Q1..Q4, months)."""
    groups: dict[tuple[str, str], list[dict]] = {}
    for column in table.get("columns", [])[1:]:
        text = fold(_heading(column))
        token = _TOKEN.search(text)
        if not token:
            continue
        kind = re.sub(r"[\d\W]+", "", token.group(0)) or "n"
        stem = fold(_TOKEN.sub(" ", text))
        groups.setdefault((stem, kind[:3]), []).append(column)
    return [g for g in groups.values() if len(g) >= 2]


def _plan_columns(plan) -> list[str]:
    if hasattr(plan, "left"):
        return [plan.left.column, plan.right.column]
    return list(getattr(plan, "columns", None) or ([plan.column] if getattr(plan, "column", None) else []))


def _same(column: dict, name: str) -> bool:
    return fold(name) in (fold(column.get("name")), fold(_heading(column)), fold(column.get("id")))


def _group_of(table: dict, names: list[str]) -> list[dict] | None:
    for group in period_groups(table):
        if names and all(any(_same(c, n) for c in group) for n in names):
            return group
    return None


def period_shortfall(question: str, plan, table: dict | None) -> Shortfall | None:
    """The question claims several periods; the plan's measure columns are some of a table's sibling period columns, not all
    (or not as many as the question counts)."""
    if table is None or getattr(plan, "operation", None) in ("count", "lookup", "filter", "select", "group"):
        return None
    wanted = claim(question)
    names = _plan_columns(plan)
    if not wanted or not names:
        return None
    group = _group_of(table, names)
    if group is None:
        return None
    covered = len({fold(n) for n in names})
    need = wanted[1] if wanted[1] is not None else len(group)
    need = min(need, len(group)) if wanted[1] is None else need
    if covered >= need:
        return None
    return Shortfall("period", wanted[0], covered, need, tuple(_heading(c) for c in group))


def row_shortfall(question: str, plan, table: dict | None) -> list[Shortfall]:
    """"all regions", "every region", "across regions": an aggregate whose filter pins that column to one value (or fewer than
    the table holds) covers a part only."""
    out: list[Shortfall] = []
    if table is None or getattr(plan, "operation", None) not in ("sum", "average", "min", "max", "count", "columns_sum"):
        return out
    asked = fold(question)
    for f in getattr(plan, "filters", None) or []:
        if f.op not in ("eq", "in"):
            continue
        column = next((c for c in table.get("columns", []) if _same(c, f.column)), None)
        if column is None:
            continue
        words = [w for w in re.findall(r"[a-z]+", fold(_heading(column))) if len(w) > 2]
        if not words:
            continue
        stem = re.escape(words[-1].rstrip("s"))
        if not re.search(rf"\b(?:all|every|each|both|across(?:\s+all)?|of all|for all)\s+(?:the\s+|of\s+the\s+)?(?:{stem}s?|{stem}ies)\b", asked):
            continue
        index = next((i for i, c in enumerate(table["columns"]) if c is column), None)
        values = {fold(cell_text(r["cells"][index])) for r in table["rows"]
                  if index is not None and index < len(r["cells"]) and cell_text(r["cells"][index]).strip()}
        values -= {v for v in values if v in ("total", "totals", "all", "overall", "subtotal", "grand total")}
        if len(values) > len({fold(t) for t in f.texts}):
            out.append(Shortfall("row", f"all {words[-1]}s", len(f.texts), len(values), tuple(sorted(values))[:6]))
    return out


def widen(plan, question: str, table: dict | None):
    """A single-column ``sum`` over rows, with a question that claims every period of that column's sibling set, becomes a
    ``columns_sum`` over exactly that set. Returns ``(plan, note)``; ``(plan, None)`` when nothing applies."""
    from docket.services.tables.plan import Aggregate, ColumnsSum

    if table is None or not isinstance(plan, Aggregate) or plan.operation != "sum" or not plan.column:
        return plan, None
    short = period_shortfall(question, plan, table)
    if short is None:
        return plan, None
    group = _group_of(table, [plan.column])
    asked = fold(question)
    if group is None or short.expected != len(group) or len(group) > 12:
        return plan, None  # a stated count that is not the set's size: ambiguous, only the checklist reports it
    if any(fold(_heading(c)) in asked or fold(c.get("name")) in asked for c in group):
        return plan, None  # the question names a particular period column itself
    if any(_same(c, f.column) for c in group for f in plan.filters):
        return plan, None
    widened = ColumnsSum(table=plan.table, operation="columns_sum", columns=[c["name"] for c in group], filters=list(plan.filters))
    return widened, {"action": "sum_widened_to_stated_period_scope", "claimed": short.claimed,
                     "from": plan.column, "columns": [c["name"] for c in group]}
