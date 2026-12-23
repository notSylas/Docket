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

from docket.services.query.citation_audit import _META_LINE, _PAGES, figures
from docket.services.query.citations import CITATION_TAG_RE

_MAX_ADDED = 4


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
        for d in figures(CITATION_TAG_RE.sub(" ", _PAGES.sub(" ", line))):
            stated.setdefault(d, line)
    missing = [d for d in stated if d not in held]
    if not missing:
        return answer, []
    added: list[Any] = []
    for d in missing:
        if any(d in figures(a.text) for a in added):
            continue
        for r in retrieved:
            if r.chunk_id in have or r.evidence_version_id not in versions:
                continue
            if d in figures(r.text):
                added.append(r)
                have.add(r.chunk_id)
                break
        if len(added) >= _MAX_ADDED:
            break
    if not added:
        return answer, []
    lines = answer.splitlines()
    for r in added:
        lines.append(r.citation_label)
    return "\n".join(lines), added
