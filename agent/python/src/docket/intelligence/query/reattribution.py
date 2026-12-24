"""Deterministic re-attribution of a stated figure to the retrieved passage that prints it.

A model that reads two passages of the right document often cites the one that names the entity and not the one that holds
the operand (the row is in the next chunk of the same table). The figure is then "not found in any cited passage" although
the document prints it. This module moves the citation, never the verification: a figure is re-attributed only when a passage
that was retrieved for the question (authorized, shown to the model) of a document the answer already cites prints that figure
verbatim as a number. The audit then runs on the enlarged citation set exactly as before (operand, binding, entity checks).
Figures that no such passage prints (a calculated result) are left to the derivation verifier, and a figure printed in no
authorized passage stays unsupported.
"""

from __future__ import annotations

import re
from decimal import Decimal
from typing import Any, Sequence

from docket.intelligence.query.citation_audit import _META_LINE, _PAGES, figures
from docket.intelligence.query.citations import CITATION_TAG_RE

_MAX_ADDED = 4

# A figure is "printed" in a passage only as a WHOLE number token: not a piece of a longer number ("208" in "2,080", "1208",
# "20,8", "12-208", "208/2025", "A208") and not a page, row or identifier number. Stricter than `figures`, which decides what
# the answer states; this decides where it may be cited.
_TOKEN = re.compile(r"(?<![\w.,/\-+])(?P<pre>[$\u20ac\u00a3\u20b9]?)(?P<num>(?:[1-9]\d{0,2}(?:,\d{3})+|0|[1-9]\d*)(?:\.\d+)?|0?\.\d+)(?P<post>\s?%|\s?percent\b|\s?per\s?cent\b)?(?![\w.,/\-]*\d|[\w])")
_IDENT_BEFORE = re.compile(r"(?:\bpages?|\bpp?\.|\bno\.|\bnos\.|\bref(?:erence)?|\bid|\brow|\bsection|\bsec\.|\bfig(?:ure)?\.?|\btable|\bnote|\bitem|\bclause|\bline|#)\s*$", re.I)
_WORD = re.compile(r"[A-Za-z]{4,}")


def _tokens(text: str) -> list[tuple[Decimal, bool, int]]:
    """(value, is_percent, offset) of every whole-number token of ``text`` that is not an identifier-like number."""
    out = []
    for m in _TOKEN.finditer(text):
        if _IDENT_BEFORE.search(text[max(0, m.start() - 12):m.start()]):
            continue
        try:
            out.append((Decimal(m.group("num").replace(",", "")).normalize(), bool(m.group("post")), m.start()))
        except Exception:  # noqa: BLE001
            continue
    return out


def _prints(text: str, value: Decimal, percent: bool) -> bool:
    return any(v == value and p == percent for v, p, _ in _tokens(text))


def _line_words(text: str, value: Decimal) -> set[str]:
    """Content words of the line(s) of ``text`` that carry the figure (its row, or its sentence)."""
    words: set[str] = set()
    for line in re.split(r"\n|(?<=[.;])\s", text):
        if any(v == value for v, _, _ in _tokens(line)):
            words |= {w.casefold() for w in _WORD.findall(line)}
    return words


def reattribute(answer: str, cited: Sequence[Any], retrieved: Sequence[Any], question: str = "") -> tuple[str, list[Any]]:
    """Returns ``(answer, added)``: ``added`` are retrieved passages now cited; the answer gains their tags.

    ``cited`` and ``retrieved`` are resolved passages (``chunk_id``, ``text``, ``evidence_version_id``, ``citation_label``)."""
    if not cited or not retrieved:
        return answer, []
    have = {c.chunk_id for c in cited}
    versions = {c.evidence_version_id for c in cited}
    held: set[Decimal] = set()
    for c in cited:
        held |= figures(c.text)
    held |= figures(question)
    stated: dict[Decimal, str] = {}
    for line in answer.splitlines():
        if not line.strip() or _META_LINE.match(line):
            continue
        clean = CITATION_TAG_RE.sub(" ", _PAGES.sub(" ", line))
        for d in figures(clean):
            stated.setdefault(d, line)
    missing = [d for d in stated if d not in held]
    if not missing:
        return answer, []
    added: list[Any] = []
    for d in missing:
        if any(_tokens(a.text) and any(v == d for v, _, _ in _tokens(a.text)) for a in added):
            continue
        line = CITATION_TAG_RE.sub(" ", _PAGES.sub(" ", stated[d]))
        # the answer says "208%" or "208 percent" only when it writes it so next to the number
        percent = any(v == d and p for v, p, _ in _tokens(line))
        candidates = [r for r in retrieved if r.chunk_id not in have and r.evidence_version_id in versions and _prints(r.text, d, percent)]
        if not candidates:
            continue
        if len(candidates) > 1:
            # Several passages print the figure: only the one that shares the answer line's own words (the entity) around it is
            # the operand's source; when none stands out, none is attributed.
            asked = {w.casefold() for w in _WORD.findall(line)} | {w.casefold() for w in _WORD.findall(question)}
            scored = sorted(((len(asked & _line_words(r.text, d)), i) for i, r in enumerate(candidates)), reverse=True)
            if scored[0][0] == 0 or (len(scored) > 1 and scored[0][0] == scored[1][0]):
                continue
            candidates = [candidates[scored[0][1]]]
        added.append(candidates[0])
        have.add(candidates[0].chunk_id)
        if len(added) >= _MAX_ADDED:
            break
    if not added:
        return answer, []
    lines = answer.splitlines()
    for r in added:
        lines.append(r.citation_label)
    return "\n".join(lines), added
