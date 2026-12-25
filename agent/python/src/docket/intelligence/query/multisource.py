"""A total asked of several documents must be a total, or say what is missing.

When the question asks for a sum across sources ("in total", "combined") the answer is complete only if it states the total, and
only if every source the question names contributed a figure. This is a deterministic completeness check on the cited passages:

* ``missing_source``: the question names two or more files and a named file is not among the cited sources (its figure was not
  found), so a sum cannot be established;
* ``total_not_stated``: figures from two or more different cited documents are given, but no stated figure is their sum.

Either way the answer stays visible but is qualified (partial) and names what is missing; a total is never invented here.
Pure functions; reads only text that was cited (hence authorized).
"""

from __future__ import annotations

import re
from decimal import Decimal
from itertools import combinations
from typing import Any, Iterable


_SUM_CUE = re.compile(r"\b(in total|total of|totals?|combined|together|altogether|sum of|in all|overall|add(?:ed)? up|aggregate)\b", re.I)
_FILE = re.compile(r"[\w\-]+\.(?:csv|xlsx|xls|pdf|docx|doc|txt|md|eml)\b", re.I)
_MAX_OPERANDS = 5
_NUMBER = re.compile(r"(?<![\w.])(\d{1,2}(?:,\d{2})+,\d{3}(?:\.\d+)?|\d{1,3}(?:,\d{3})+(?:\.\d+)?|\d+(?:\.\d+)?)(?![\w])")


def _values(text: str) -> set[Decimal]:
    """The numbers in `text`; a comma is a thousands separator only before exactly three digits (a CSV cell boundary is not one)."""
    return {Decimal(m.replace(",", "")) for m in _NUMBER.findall(text)}


# "total revenue" in "How much larger was the total revenue of A than B's?" names the row asked about, not a sum across sources.
# Words that only describe the quantity ("total", "totals", "overall", "in all") do not ask for a sum when the question compares.
_EXPLICIT_SUM = re.compile(r"\b(in total|total of|combined|together|altogether|sum of|add(?:ed)? up|aggregate)\b", re.I)
_COMPARES = re.compile(r"(?i)\b(?:differences?|differ\w*|than|compared?\s+(?:to|with)|versus|vs\.?|(?:how much|by how much)\s+(?:more|less|larger|smaller|higher|lower|greater|bigger|fewer)|"
                       r"(?:larger|smaller|higher|lower|greater|bigger)\s+than|change[sd]?|increase[sd]?|decrease[sd]?)\b")


def asks_for_total(question: str) -> bool:
    if not _SUM_CUE.search(question):
        return False
    return bool(_EXPLICIT_SUM.search(question)) or not _COMPARES.search(question)


def _is_year(v: Decimal) -> bool:
    return v == v.to_integral_value() and 1900 <= v <= 2100


def _doc(p: Any) -> str:
    return getattr(p, "source_display_name", "") or ""


def check(question: str, answer: str, cited: Iterable[Any]) -> dict[str, str] | None:
    """`None` when nothing is missing; otherwise `{"code", "detail"}` naming what is missing."""
    if not asks_for_total(question):
        return None
    passages = list(cited)
    names = {_doc(p).casefold() for p in passages}
    named = list(dict.fromkeys(f.casefold() for f in _FILE.findall(question)))
    if len(named) >= 2:
        missing = [f for f in named if f not in names]
        if missing:
            return {"code": "sum_incomplete", "detail": f"no figure was found in {', '.join(missing)}, so the total across {', '.join(named)} cannot be established"}
    docs = sorted({_doc(p) for p in passages if _doc(p)})
    if len(docs) < 2:
        return None
    stated = {v for v in _values(answer) if not _is_year(v)}
    # a stated figure that exactly one cited document prints is that document's operand
    by_doc: dict[str, Decimal] = {}
    for v in stated:
        owners = [d for d in docs if any(v in _values(getattr(p, "text", "") or "") for p in passages if _doc(p) == d)]
        if len(owners) == 1 and owners[0] not in by_doc:
            by_doc[owners[0]] = v
    if len(by_doc) < 2:
        return None
    operands = list(by_doc.items())[:_MAX_OPERANDS]
    for r in range(2, len(operands) + 1):
        for combo in combinations(operands, r):
            if sum((v for _, v in combo), Decimal(0)) in stated:
                return None
    shown = "; ".join(f"{v:f} ({d})" for d, v in operands)
    return {"code": "sum_incomplete", "detail": f"the answer gives {shown} but states no total of them"}
