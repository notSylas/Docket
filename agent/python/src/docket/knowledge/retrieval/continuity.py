"""Sentence continuity across chunk boundaries.

Plain-text and PDF-section chunks are cut at a fixed size, so a sentence can straddle two chunks: "All control frames
MUST have a payload" ends one chunk and "length of 125 bytes or less and MUST NOT be fragmented." starts the next. The
chunk that matches the question is then the half that lacks the answer. For each passage chosen as evidence whose first
or last sentence is cut by a chunk boundary, `bridge_boundaries` adds the rest of that one sentence from the adjacent
chunk (the immediately preceding / following chunk of the same document, contiguous in its source). Bounded: at most
`MAX_BRIDGE_CHARS` per side and `MAX_TOTAL_CHARS` per question, a neighbour that is itself in the evidence is never
repeated, and nothing is added to a chunk that does not end or begin mid-sentence. The stored chunk, its id and its
citation label are untouched; only the text shown to the model is extended. Read-only.
"""

from __future__ import annotations

from docket.knowledge.retrieval.authorization import permits

import dataclasses
import json
import logging
import re
from collections.abc import Sequence
from typing import Any

from sqlalchemy import text as sql

logger = logging.getLogger(__name__)

MAX_BRIDGE_CHARS = 320
MAX_TOTAL_CHARS = 1600

_SENTENCE_END = re.compile(r"[.!?][\"')\]”’]*(?:\s|$)")
_TERMINAL = ".!?:;)]}\"'”’"
_NEIGHBOURS = sql(
    "SELECT c.id, c.ordinal, c.text, c.evidence_unit_id, u.unit_kind, u.locator_json "
    "FROM chunks c JOIN evidence_units u ON u.id = c.evidence_unit_id "
    "WHERE c.evidence_version_id = :v AND c.ordinal IN (:lo, :hi) AND EXISTS (SELECT 1 FROM evidence_versions v JOIN sources s ON s.id=v.source_id WHERE v.id=c.evidence_version_id AND v.status IN ('READY','TEXT_READY') AND s.status='ACTIVE')"
)
_ORDINAL = sql("SELECT c.ordinal, c.evidence_unit_id, u.unit_kind, u.locator_json FROM chunks c "
               "JOIN evidence_units u ON u.id = c.evidence_unit_id WHERE c.id = :id AND c.evidence_version_id = :v")


def ends_mid_sentence(chunk_text: str, next_text: str) -> bool:
    """The chunk stops without sentence punctuation and the next one carries on in lower case."""
    tail, head = chunk_text.rstrip(), next_text.lstrip()
    return bool(tail) and bool(head) and tail[-1] not in _TERMINAL and head[0].islower() and not tail.endswith(("\n\n",))


def continuation(next_text: str, limit: int = MAX_BRIDGE_CHARS) -> str:
    """The rest of the cut sentence: `next_text` up to and including the first sentence end (at most `limit` chars,
    cut at a word boundary when no sentence end comes earlier)."""
    m = _SENTENCE_END.search(next_text)
    cut = m.end() if m and m.end() <= limit else None
    if cut is None:
        cut = next_text.rfind(" ", 0, limit)
        cut = limit if cut <= 0 else cut
    return next_text[:cut].rstrip()


def lead_in(prev_text: str, limit: int = MAX_BRIDGE_CHARS) -> str:
    """The start of the cut sentence: the tail of `prev_text` after its last sentence end or blank line."""
    body = prev_text.rstrip()
    start = 0
    for m in _SENTENCE_END.finditer(body):
        start = m.end()
    start = max(start, body.rfind("\n\n") + 2 if "\n\n" in body else 0)
    tail = body[start:].lstrip()
    if len(tail) > limit:
        tail = tail[-limit:]
        tail = tail[tail.find(" ") + 1:] if " " in tail else tail
    return tail


def _contiguous(a: Any, b: Any) -> bool:
    """`a` and `b` (neighbour rows, first before second) join without a gap: the same unit, or text units whose stored
    character ranges meet."""
    if a.evidence_unit_id == b.evidence_unit_id:
        return True
    try:
        la, lb = json.loads(a.locator_json or "{}"), json.loads(b.locator_json or "{}")
    except ValueError:
        return False
    return (
        isinstance(la, dict) and isinstance(lb, dict) and a.unit_kind == b.unit_kind == "text_lines"
        and la.get("char_end") is not None and la.get("char_end") == lb.get("char_start")
    )


def bridge_boundaries(engine: Any, resolved: Sequence[Any], max_total: int = MAX_TOTAL_CHARS) -> list[Any]:
    """`resolved` (best first) with the cut first/last sentence of each passage completed from its neighbour.
    Returns the same list when nothing needs bridging or on any failure."""
    items = [e for e in resolved if permits(e.evidence_version_id)]
    if not items:
        return items
    try:
        present = {e.chunk_id for e in items}
        budget = max_total
        out = list(items)
        with engine.connect() as conn:
            for i, e in enumerate(items):
                if budget <= 0:
                    break
                row = conn.execute(_ORDINAL, {"id": e.chunk_id, "v": e.evidence_version_id}).first()
                if row is None or e.formula_regions:
                    continue
                ordinal = row.ordinal
                if ordinal is None:
                    continue
                neighbours = {n.ordinal: n for n in conn.execute(
                    _NEIGHBOURS, {"v": e.evidence_version_id, "lo": ordinal - 1, "hi": ordinal + 1}).all()}
                me = type("Row", (), {"evidence_unit_id": row.evidence_unit_id, "unit_kind": row.unit_kind,
                                      "locator_json": row.locator_json})
                text = e.text
                before = after = ""
                nxt, prev = neighbours.get(ordinal + 1), neighbours.get(ordinal - 1)
                if (nxt is not None and nxt.id not in present and _contiguous(me, nxt)
                        and ends_mid_sentence(e.text, nxt.text)):
                    after = continuation(nxt.text, min(MAX_BRIDGE_CHARS, budget))
                if (prev is not None and prev.id not in present and _contiguous(prev, me)
                        and text[:1].islower() and prev.text.rstrip()[-1:] not in _TERMINAL):
                    before = lead_in(prev.text, min(MAX_BRIDGE_CHARS, max(budget - len(after), 0)))
                if not before and not after:
                    continue
                budget -= len(before) + len(after)
                joiner_after = "" if e.text[-1:].isspace() else " "
                out[i] = dataclasses.replace(
                    e, text=(before + (" " if before and not before[-1:].isspace() else "") + e.text
                             + (joiner_after + after if after else "")),
                )
        return out
    except Exception:  # an optional improvement: the ordinary evidence stands
        logger.warning("chunk-boundary bridging failed; evidence unchanged", exc_info=True)
        return items
