"""The precision the question asks for ("to one decimal place", "to the nearest penny"), applied to a displayed figure.

The exact Decimal result is never changed: ``value`` stays exact and the calculation record keeps every operand. Only the SHOWN figure
(`OperationResult.rounded`, `Combined.shown`) is rounded, half up, to the places the question names, so that the answer states the
figure in the form that was asked for and still says it was rounded.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

_WORDS = {"zero": 0, "no": 0, "one": 1, "two": 2, "three": 3, "four": 4}
_PLACES = re.compile(r"\b(?:to|with|at|in|round(?:ed)?(?: to)?|give(?: it)? to|using)\s+(zero|no|one|two|three|four|\d)\s+decimal\s+places?\b"
                     r"|\b(zero|no|one|two|three|four|\d)[- ]decimal[- ]places?\b", re.IGNORECASE)
_NEAREST = re.compile(r"\bto the nearest (penny|cent|pence)\b|\bnearest (whole number|integer|unit)\b|\bnearest tenth\b|\bnearest hundredth\b", re.IGNORECASE)


def requested_places(question: str) -> int | None:
    """The number of decimal places the question asks for; None when it asks for none."""
    found = _PLACES.search(question)
    if found:
        word = (found.group(1) or found.group(2)).lower()
        return _WORDS.get(word, int(word) if word.isdigit() else None)
    near = _NEAREST.search(question)
    if near:
        text = near.group(0).lower()
        return 2 if re.search(r"penny|cent|pence|hundredth", text) else 1 if "tenth" in text else 0
    return None


def quantize(value: str | Decimal, places: int) -> str | None:
    """The value rounded half up to ``places`` decimals, as plain text; None when it already has no more decimals than that."""
    try:
        number = Decimal(str(value))
    except InvalidOperation:
        return None
    if -number.as_tuple().exponent <= places:  # type: ignore[operator]
        return None
    return format(number.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP), "f")


def apply_result(result, question: str):
    """The result with its SHOWN figure in the requested precision (its exact value and record are untouched)."""
    from dataclasses import replace

    places = requested_places(question)
    if places is None or result.value is None or result.operation in ("lookup", "filter", "count", "compare", "group", "extremum_lookup"):
        return result
    short = quantize(result.value, places)
    return replace(result, rounded=short) if short is not None else result


def apply_combined(combined, question: str) -> None:
    places = requested_places(question)
    if places is None or combined.value is None:
        return
    short = quantize(combined.value, places)
    if short is not None:
        combined.shown = f"{short}%" if combined.shown.endswith("%") else short
        combined.notes.append(f"Shown to {places} decimal place{'s' if places != 1 else ''} as asked; the exact figure is {format(combined.value, 'f')}.")
