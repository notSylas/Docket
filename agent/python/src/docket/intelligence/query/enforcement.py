"""Verification is authoritative: a figure the audit could not support never reaches a successful answer.

The audit (`citation_audit`) records WHICH figures of the draft answer no evidence supports (`checked["unsupported_figures"]`).
This module is the one place that acts on that record. It does not relabel and it does not append a warning beside the figure:
it removes every claim that carries an unsupported figure, together with every line of the draft that merely talked about
that figure ("none of the cited passages contains ..."), and then decides what is left:

* nothing material is left: the answer is withdrawn (an abstention that states no figure);
* supported figures are left: an explicitly partial answer made only of those, plus one closed sentence saying that a
  figure was withheld (the sentence names no number).

The result is re-checked: if any withheld figure is still readable in the text, the answer is withdrawn instead. The
daemon applies the same rule to whatever the worker returns (`agent/daemon/src/kernel/envelope.rs::enforce`), so a
worker that fails to withhold is still not believed.
"""

from __future__ import annotations

import re
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation

from docket.intelligence.query import citation_audit as ca
from docket.intelligence.query import direction
from docket.intelligence.query.citations import CITATION_TAG_RE

#: Violation codes that mean "a figure stated in the answer is not supported for what was asked".
SUPPORT_CODES = frozenset({ca.NUMERIC, ca.UNBOUND, ca.CELL_UNBOUND, ca.OFF_TOPIC, ca.INJECTION_SOLE}) | direction.CODES

WITHDRAWN_NOTE = ("Not established: a figure for this question could not be confirmed from the cited passages, "
                  "so none is given.")
PARTIAL_NOTE = ("Not established: one or more figures in the draft answer could not be confirmed from the cited passages and were "
                "withheld; only what the passages support is shown.")

_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z\[(])")
_META = re.compile(r"^\s*(?:Note:|Not established:|Cited source|Computed by Docket|Column headings|Row label as stored)", re.I)
_YEAR = re.compile(r"^(?:19|20)\d{2}$")


# a math block whose only line was withheld: its delimiters must not stay behind as an empty block
_EMPTY_MATH = re.compile(r"(?m)^[ \t]*(?:\$\$|\\\[)[ \t]*\n(?:[ \t]*\n)*[ \t]*(?:\$\$|\\\])[ \t]*(?:\n|$)")


@dataclass
class Withheld:
    text: str            # what remains of the answer (or the withdrawal wording)
    withdrawn: bool      # nothing material remained: the answer is an abstention
    removed: int         # claims removed


def unsupported(record: dict) -> set[Decimal]:
    """The figures the audit says nothing supports, from `checked["unsupported_figures"]`."""
    out: set[Decimal] = set()
    listed = (record.get("checked") or {}).get("unsupported_figures")
    for text in listed if isinstance(listed, list) else ():
        try:
            out.add(Decimal(str(text)).normalize())
        except InvalidOperation:
            continue
    return out


def violates(record: dict) -> bool:
    return any(v.get("code") in SUPPORT_CODES for v in record.get("violations") or [] if isinstance(v, dict))


def _segments(answer: str) -> list[str]:
    out: list[str] = []
    for line in answer.splitlines():
        if not line.strip():
            continue
        if _META.match(line):
            out.append(line)
            continue
        out.extend(p for p in _SENTENCE.split(line) if p.strip())
    return out


def _figs(text: str) -> set[Decimal]:
    return ca.figures(CITATION_TAG_RE.sub(" ", text))


def withhold(answer: str, record: dict, question: str = "") -> Withheld | None:
    """None when the audit found no unsupported figure. Never raises."""
    try:
        if not violates(record):
            return None
        from docket.intelligence.query.table_rows import is_guard_answer

        if is_guard_answer(answer):
            return None  # the application's own refusal text (it quotes a row label such as "ROW-1"): it states no claim about the evidence
        bad = unsupported(record)
        asked = ca.figures(question)
        kept: list[str] = []
        removed = 0
        for seg in _segments(answer):
            has_bad = bool(_figs(seg) & bad)
            # a note the application wrote about a figure (even one that is not itself unsupported) refers to the draft: gone with it
            if has_bad or (_META.match(seg) and ("Not established" in seg or "none of the cited" in seg)):
                removed += 1 if has_bad else 0
                continue
            kept.append(seg)
        body = [s for s in kept if not _META.match(s)]
        material = {d for s in body for d in _figs(s)} - asked
        material = {d for d in material if not (d == d.to_integral_value() and _YEAR.match(str(int(d))))}
        if not bad:
            # the audit said a figure is unsupported but could not say which: nothing can be kept safely
            return Withheld(WITHDRAWN_NOTE, True, removed or 1)
        if not material:
            return Withheld(WITHDRAWN_NOTE, True, removed or 1)
        text = "\n".join([*kept, PARTIAL_NOTE])
        text = _EMPTY_MATH.sub("", text)
        if _figs(text) & bad:
            return Withheld(WITHDRAWN_NOTE, True, removed or 1)
        return Withheld(text, False, removed)
    except Exception:  # noqa: BLE001 -- on any fault the safe result is a withdrawal
        return Withheld(WITHDRAWN_NOTE, True, 1)
