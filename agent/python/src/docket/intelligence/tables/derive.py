"""Deterministic derived figures computed by code from a result the engine already verified.

A difference between two stated values, with a question that asks for it "as a percentage of" one of them, is
(difference / that value) * 100. The base is the side whose own filter value the question names after "percent of";
if that cannot be told, nothing is derived and the request stays unsupported. No model supplies or checks a number.
"""

from __future__ import annotations

import re
from decimal import Decimal, InvalidOperation

from docket.intelligence.tables.engine import OperationResult
from docket.intelligence.tables.plan import Pairwise, Plan
from docket.intelligence.tables.units import fold, parse_amount

_PERCENT_OF_RE = re.compile(r"(?:\bpercent(?:age)?|\bper cent|%)\s+of\s+(?:the\s+)?(.+)$")


def _side_named(tail: str, side) -> bool:
    amounts = {p[0] for p in (parse_amount(t) for t in re.findall(r"\d[\d,]*\.?\d*", tail)) if p}
    for item in side.filters:
        for value in item.texts:
            parsed = parse_amount(value)
            if parsed and parsed[0] in amounts:
                return True
            if fold(value) and re.search(rf"(?<!\w){re.escape(fold(value))}(?!\w)", tail):
                return True
    return False


def percent_base(plan: Plan, question: str) -> str | None:
    """``"left"`` or ``"right"``: the operand a difference is expressed as a percentage of, when the question names
    exactly one of them after "percent of"; None otherwise (or when the plan is not a difference)."""
    if not isinstance(plan, Pairwise) or plan.operation != "difference":
        return None
    found = _PERCENT_OF_RE.search(fold(question).rstrip("?. "))
    if found is None:
        return None
    tail = found.group(1)
    left, right = _side_named(tail, plan.left), _side_named(tail, plan.right)
    return "left" if left and not right else "right" if right and not left else None


def percent_note(result: OperationResult, question: str) -> str | None:
    """The derived line, or None when no base is established or a base is zero or unreadable."""
    base = percent_base(result.plan, question)
    if base is None or result.operation != "difference" or len(result.operands) != 2 or result.value is None:
        return None
    operand = result.operands[0 if base == "left" else 1]
    try:
        denominator, difference = Decimal(operand.number), Decimal(result.value)
    except (InvalidOperation, TypeError):
        return None
    if denominator == 0:
        return None
    percent = (difference / denominator * 100).quantize(Decimal("0.01"))
    return (f"as a percentage of the {base} value ({operand.original}) the difference is {percent}% "
            f"({difference} / {denominator} x 100, computed by Docket)")
