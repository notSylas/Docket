"""Derived forms of extracted cell values, kept apart from the originals.

Only unambiguous cases are converted. Anything uncertain (``1.234,5``, ``007``,
``03/04/2026``) yields ``None`` and keeps just its original text.
"""

from __future__ import annotations

import re
from datetime import date
from decimal import Decimal

_NUMBER_RE = re.compile(
    r"^(?P<open>\()?\s*(?P<sign>[-+−])?\s*(?P<currency>[$£€¥₹])?\s*(?P<sign2>[-−])?\s*"
    r"(?P<number>(?:\d{1,3}(?:,\d{3})+|\d+)(?:\.\d+)?|\.\d+)\s*(?P<percent>%)?\s*(?P<close>\))?$"
)
_ISO_DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def derive_value(text: object) -> dict | None:
    """``{"type": "number", "number": "-1234.50", ...}`` or ``{"type": "date",
    "date": "2026-01-31"}`` for a text value that can only mean one thing."""
    if not isinstance(text, str):
        return None
    value = text.strip()
    if _ISO_DATE_RE.match(value):
        try:
            return {"type": "date", "date": date.fromisoformat(value).isoformat()}
        except ValueError:
            return None
    match = _NUMBER_RE.match(value)
    if not match or bool(match["open"]) != bool(match["close"]):
        return None
    number = match["number"]
    if len(number) > 1 and number[0] == "0" and number[1].isdigit():
        return None  # an identifier or code, not a quantity
    signs = [s for s in (match["sign"], match["sign2"]) if s]
    if len(signs) > 1 or (match["open"] and signs):
        return None
    negative = bool(match["open"]) or bool(signs and signs[0] != "+")
    amount = Decimal(number.replace(",", ""))
    out = {"type": "number", "number": str(-amount if negative else amount)}
    if match["currency"]:
        out["currency"] = match["currency"]
    if match["percent"]:
        out["percent"] = True
    return out
