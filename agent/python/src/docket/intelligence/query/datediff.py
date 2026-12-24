"""Q2 (deterministic, not yet model-verified): a stated number of days between two calendar dates, recomputed exactly.

"The footbridge opens 221 days after the flood barrier was completed" states a figure no passage prints. It is supported only when
(1) two different calendar dates are PRINTED in the cited passages (or given by the question), (2) the answer itself also writes both
dates (its working is visible), and (3) the stated figure equals the exact number of days between them, with the unit "day(s)" next to
the figure. Anything else (a date no passage prints, an off-by-one count, a month or week count) is not accepted here. Pure functions.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

from docket.intelligence.tables.units import cell_text

_MONTHS = {m: i for i, m in enumerate(
    ("january february march april may june july august september october november december").split(), 1)}
_NAME = r"(jan(?:uary)?|feb(?:ruary)?|mar(?:ch)?|apr(?:il)?|may|june?|july?|aug(?:ust)?|sep(?:t(?:ember)?)?|oct(?:ober)?|nov(?:ember)?|dec(?:ember)?)"
_DMY = re.compile(rf"(?i)\b(\d{{1,2}})(?:st|nd|rd|th)?\s+(?:of\s+)?{_NAME}\.?,?\s+((?:19|20)\d{{2}})\b")
_MDY = re.compile(rf"(?i)\b{_NAME}\.?\s+(\d{{1,2}})(?:st|nd|rd|th)?,?\s+((?:19|20)\d{{2}})\b")
_ISO = re.compile(r"\b((?:19|20)\d{2})-(\d{2})-(\d{2})\b")
_DAYS_AFTER = re.compile(r"(?i)^\s*(?:\*\*)?\s*(?:calendar\s+|whole\s+)?days?\b")


def _month(name: str) -> int | None:
    key = name.casefold()
    for full, i in _MONTHS.items():
        if full.startswith(key[:3]) and (full == key or full.startswith(key)):
            return i
    return None


def dates_in(text: str) -> set[date]:
    out: set[date] = set()

    def add(y: int, m: int | None, d: int) -> None:
        try:
            if m:
                out.add(date(y, m, d))
        except ValueError:
            pass

    for g in _DMY.finditer(text):
        add(int(g[3]), _month(g[2]), int(g[1]))
    for g in _MDY.finditer(text):
        add(int(g[3]), _month(g[1]), int(g[2]))
    for g in _ISO.finditer(text):
        add(int(g[1]), int(g[2]), int(g[3]))
    return out


def day_counts(claims: str) -> dict[Decimal, int]:
    """Whole numbers written directly before the word day(s) in ``claims`` (value -> position)."""
    out: dict[Decimal, int] = {}
    for g in re.finditer(r"(?<![\w.,])(\d{1,6}(?:,\d{3})*)\s*(?:calendar\s+|whole\s+)?days?\b", claims, re.I):
        out.setdefault(Decimal(g[1].replace(",", "")), g.start())
    return out


def verify_day_count(target: Decimal, claims: str, passage_texts: list[str], question: str = "") -> dict | None:
    """The two dates behind ``target`` days, or None. Both must be printed in a cited passage or the question AND written in the answer."""
    if target <= 0 or target != target.to_integral_value() or target not in day_counts(claims):
        return None
    printed: set[date] = set(dates_in(question))
    for text in passage_texts:
        printed |= dates_in(text)
    written = dates_in(claims) & printed
    ordered = sorted(written)
    for i, first in enumerate(ordered):
        for second in ordered[i + 1:]:
            if (second - first).days == int(target):
                return {"from": first.isoformat(), "to": second.isoformat(), "days": int(target)}
    return None


# -- routing: a day span between two dates that only prose can hold -----------------------------------------------------------
_SPAN_ASKED = re.compile(
    r"(?i)\b(?:how\s+many\s+(?:calendar\s+|whole\s+)?days|(?:what\s+is\s+the\s+)?number\s+of\s+days)\b"
    r"(?=.*\b(?:after|before|between|since|until|later|earlier|elapsed?|passed|from)\b)")
_AGGREGATE = re.compile(r"(?i)\b(?:total|sum|combined|altogether|average|mean)\b")
_DATE_LIKE = re.compile(rf"(?i)\b\d{{1,2}}[/.]\d{{1,2}}[/.](?:\d{{4}}|\d{{2}})\b|\b{_NAME}\.?[\s-]+(?:(?:19|20)\d{{2}}|\d{{2}})\b|\b\d{{1,2}}[\s-]+{_NAME}\b")


def asks_day_span(question: str) -> bool:
    """A count of days between two events (not a total or average of a column of day figures)."""
    return bool(_SPAN_ASKED.search(question)) and not _AGGREGATE.search(question)


def holds_dates(table: dict) -> bool:
    """A stored table with a column that could supply a date: a heading that says date, or any cell or heading printing one
    (full, numeric, month-year or day-month)."""
    printed = []
    for column in table.get("columns", []):
        printed.extend([column.get("name") or "", *(column.get("header_path") or [])])
    if any(re.search(r"(?i)(?<!\bto )(?<!\bup to )\bdates?\b", h.replace("_", " ")) for h in printed):    # "Spend to date" holds no date
        return True
    for row in table.get("rows", []):
        printed.extend(cell_text(cell) for cell in row.get("cells", []))
    return any(dates_in(t) or _DATE_LIKE.search(t) for t in printed)
