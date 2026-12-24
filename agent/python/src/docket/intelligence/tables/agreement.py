"""Does the operation a plan executes agree with the operation the question's own words ask for?

A plan can be structurally valid, grounded in the question's names and periods, and executed exactly, and still answer another
question: a DIFFERENCE of two quarters for "by what percentage did it change", a lookup of one cell for "how many times larger".
Every figure in such an answer is true, so no later check can see the error; the question's operation family is therefore
read from its words here, deterministically, and compared with the plan's:

* `asked_family(question)`: the one operation family the wording fixes ("percent_change", "ratio", "gap"), or None;
* `check(plan, question, ...)`: refuses a plan of another family unless the table itself stores the measure asked for (a
  "% change" column, a "variance" column), because then reading the stored cell IS the asked operation;
* `repair(data, question)`: when the wording unambiguously implies an operation the engine supports and the planner wrote the
  nearer one (a difference of two cells for a percentage change), the plan is rewritten into the typed `combine` plan of
  the same two cells. Nothing is invented: both operands come from the planner's own sides, are validated and grounded as any
  part is, and the arithmetic is exact Decimal arithmetic in code. Otherwise the plan is refused (never run silently).

Pure functions over the question text and the plan; no model call.
"""

from __future__ import annotations

import re

from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.units import fold

_PERCENT = re.compile(r"\bpercent(?:age)?\b|\bper cent\b|%")
_POINTS = re.compile(r"\bpercent(?:age)?[- ]points?\b|\bpp\b")
_CHANGE = re.compile(r"\b(?:chang(?:e|ed|es)|increas(?:e|ed|es)|decreas(?:e|ed|es)|gr(?:ew|ow|owth|own)|fell|fall|fallen|rose|rise|risen|"
                     r"drop(?:ped)?|declin(?:e|ed|es)|went (?:up|down)|gain(?:ed)?|lost)\b")
_OF = re.compile(r"\b(?:percent(?:age)?|per cent)\s+of\b|\bas a (?:percent(?:age)?|share|proportion|fraction)\b|\bshare of\b")
_RATIO = re.compile(r"\bratio\b|\bhow many times\b|\btimes (?:as )?(?:larger|greater|more|higher|bigger|as)\b|\bmultiple of\b|\b(?:two|three|four)[- ]?fold\b")
_GAP = re.compile(r"\bdifference between\b|\bgap between\b|\bhow much (?:more|less|higher|lower|larger|smaller|greater|bigger|fewer)\b|"
                  r"\bhow many (?:more|fewer|less)\b|\bby how much\b")
_STORED = {
    "percent_change": re.compile(r"percent|%|change|growth|increase|decrease|variance|yoy|y/y"),
    "ratio": re.compile(r"ratio|multiple|times"),
    "gap": re.compile(r"difference|variance|gap|change|delta|\+/-|net"),
}

#: operations that read one stored figure back, or relate two figures by arithmetic in the plan itself
_READS = frozenset({"lookup", "filter"})
_AGGREGATES = frozenset({"sum", "average", "min", "max", "count", "row_sum", "row_average", "row_min", "row_max", "columns_sum", "group"})


def asked_family(question: str) -> str | None:
    """The operation family the wording fixes: "percent_change", "ratio" or "gap" (an absolute difference); None when it
    names none of them, or when the words conflict ("percentage points" is an absolute difference of two percentages, a
    "percent of" a share, neither a percent change)."""
    asked = fold(question)
    if _POINTS.search(asked):
        return "gap" if _GAP.search(asked) or _CHANGE.search(asked) else None
    if _PERCENT.search(asked) and _CHANGE.search(asked) and not _OF.search(asked):
        return "percent_change"
    if _OF.search(asked):
        return None  # a share or a percentage of a total: the percent-of checks (`question._HEADING_CALC_RE`, `percent_base`) judge it
    if _RATIO.search(asked):
        return "ratio"
    if _GAP.search(asked) and not _PERCENT.search(asked):
        return "gap"
    return None


def _kind(plan) -> str:
    return getattr(plan, "operation", "")


def _stores(family: str, plan, context: tuple[str, ...]) -> bool:
    """The table prints the measure the family names ("% change", "variance"), in a column the plan reads or in its caption."""
    from docket.intelligence.tables.plan import plan_columns, plan_filters

    # the stored measure may sit in a column the plan reads or in the printed block heading of the row it selects
    own = " | ".join([*plan_columns(plan), *(t for f in plan_filters(plan) for t in f.texts)]).casefold().replace("_", " ")
    return bool(_STORED[family].search(own) or _STORED[family].search(" ".join(context).casefold()))


def check(plan, question: str, table: dict, *, context: tuple[str, ...] = ()) -> None:
    """Refuse a plan whose operation is not the family the question's wording fixes. A plan that reads a stored figure is allowed
    only when the table itself stores that measure."""
    family = asked_family(question)
    if family is None:
        return
    operation = _kind(plan)
    if family == "percent_change":
        if operation in _READS and _stores(family, plan, context):
            return
        raise Refusal("plan_mismatch", "the question asks for a percentage change, but the plan "
                      + ("reads one figure" if operation in _READS else f"computes a {operation}") + " and the table does not store a percentage change here",
                      operation_intent="percent_change")
    if family == "ratio":
        if operation in _READS and _stores(family, plan, context):
            return
        raise Refusal("plan_mismatch", "the question asks for a ratio of two figures, but the plan "
                      + ("reads one figure" if operation in _READS else f"computes a {operation}"), operation_intent="ratio")
    if family == "gap" and operation in _AGGREGATES and operation != "group":
        # "how much more ... than ...": a single total, average or count is not a difference of two figures
        if operation in ("row_max", "row_min", "max", "min"):
            return  # the highest or lowest value is asked for through another wording; the intent check judges it
        raise Refusal("plan_mismatch", f"the question asks for a difference between two figures, but the plan computes a {operation}",
                      operation_intent="gap")


def _lookup_of(side: dict, table: object) -> dict | None:
    filters, column = side.get("filters"), side.get("column")
    if not isinstance(filters, list) or not filters or not isinstance(column, str) or not column:
        return None
    return {"operation": "lookup", "table": table, "filters": filters, "columns": [column]}


def repair(data: dict, question: str) -> tuple[dict | None, dict | None]:
    """`(repaired plan, note)` or `(None, None)`. Only the one rewrite the wording unambiguously fixes and the engine supports:
    a plain `difference` plan for a percentage-change question becomes the `combine` `percent_change` plan of the same two single
    cells (which orders the base from the question's and the headings' own time order and divides by the base). A `combine`
    whose kind is another arithmetic on the same two parts takes the kind the wording asks for."""
    if asked_family(question) != "percent_change" or not isinstance(data, dict):
        return None, None
    if data.get("operation") == "difference" and isinstance(data.get("left"), dict) and isinstance(data.get("right"), dict):
        left, right = _lookup_of(data["left"], data.get("table")), _lookup_of(data["right"], data.get("table"))
        if left is None or right is None:
            return None, None
        return ({"operation": "combine", "combine": "percent_change", "parts": [right, left]},
                {"action": "plan_operation_repaired_to_match_question", "from": "difference", "to": "percent_change",
                 "reason": "the question asks for a percentage change; the plan subtracted the two figures"})
    if data.get("operation") == "combine" and data.get("combine") in ("difference", "compare", "report", "percent_of", "ratio"):
        parts = data.get("parts")
        if isinstance(parts, list) and len(parts) == 2 and all(isinstance(p, dict) and p.get("operation") == "lookup" for p in parts):
            return ({**data, "combine": "percent_change"},
                    {"action": "plan_operation_repaired_to_match_question", "from": data["combine"], "to": "percent_change",
                     "reason": "the question asks for a percentage change of the two figures"})
    return None, None
