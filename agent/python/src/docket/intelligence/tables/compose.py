"""Mixed evidence: a table result composed with text the document itself states, each component cited on its own.

Some questions need a figure the engine computes from a table AND something the same document says in prose (a limit stated
in a paragraph, a policy sentence, two amounts that add up to a transfer). This module attaches such text components to a
table outcome. It is deliberately small and mechanical:

* a component names a document and a literal span of text (a number as printed, or a phrase). The span must occur in a
  passage of an AUTHORIZED version of that document; otherwise nothing is composed and the reason is returned. No span is
  ever searched for in, or cited from, a document outside the caller's scope;
* a ``quote`` is stated back as the sentence of the passage that holds the span, with that passage's own citation;
* a ``figure_sum`` adds numbers that the text states: every term is located and cited on its own, and the total is computed
  by code from the printed figures (amounts in one currency; anything else is refused). No number comes from a model;
* the table part of the answer is left exactly as the engine rendered it.

Where the spans come from is not decided here: the caller supplies them (the oracle harness supplies verified spans; no
extractor of spans from free text exists yet).
"""

from __future__ import annotations

import math
import re
from dataclasses import dataclass, field, replace
from decimal import Decimal
from typing import Iterable

from docket.documents.structure.passages import load_chunks
from docket.intelligence.tables.query import TableOutcome
from docket.intelligence.tables.units import fold, parse_amount

_WINDOW = 320


@dataclass
class Component:
    kind: str  # "quote" | "figure_sum"
    document: str
    texts: list[str]  # one span for a quote; the terms of a sum
    label: str | None = None


@dataclass
class Located:
    text: str
    chunk_id: str
    start: int
    end: int
    quote: str
    citation: str
    document: str
    ambiguous_in: int = 1  # how many distinct passages hold the same span


@dataclass
class Composition:
    outcome: TableOutcome
    supported: bool
    problems: list[str] = field(default_factory=list)
    components: list[dict] = field(default_factory=list)


def _flat(text: str) -> str:
    return " ".join(str(text).split())


def _find(chunk_text: str, span: str) -> tuple[int, int] | None:
    """The span as printed, not inside a longer number or word."""
    text, target = _flat(chunk_text), _flat(span)
    if not target:
        return None
    number = bool(re.fullmatch(r"[$€£]?\(?[\d][\d,.]*\)?%?", target))
    for found in re.finditer(re.escape(target), text, re.IGNORECASE):
        before = text[found.start() - 1] if found.start() else " "
        after = text[found.end()] if found.end() < len(text) else " "
        if number and (before.isdigit() or after.isdigit() or (before in ",." and found.start() > 1 and text[found.start() - 2].isdigit())
                       or (after in ",." and found.end() + 1 < len(text) and text[found.end() + 1].isdigit())):
            continue
        if not number and (before.isalnum() or after.isalnum()):
            continue
        return found.start(), found.end()
    return None


def _sentence(text: str, start: int, end: int) -> str:
    text = _flat(text)
    left = max(text.rfind(". ", 0, start) + 2, start - _WINDOW, 0)
    right = text.find(". ", end)
    right = len(text) if right == -1 else right + 1
    right = min(right, end + _WINDOW)
    piece = text[left:right].strip()
    return ("…" if left > 0 else "") + piece + ("…" if right < len(text) else "")


def _versions_of(engine, document: str, allowed: set[str]) -> list[str]:
    stem = fold(document)
    found = []
    for version_id in sorted(allowed):
        record = engine._reader.record(version_id, allowed)  # noqa: SLF001 -- same family
        name = fold((record or {}).get("identity", {}).get("file_name", ""))
        if name and (name == stem or name.startswith(stem) or stem in name):
            found.append(version_id)
    return found


def locate(engine, document: str, span: str, allowed: set[str]) -> tuple[list[Located], str | None]:
    """Every passage of the document's authorized versions that holds the span; or the reason there is none."""
    versions = _versions_of(engine, document, allowed)
    if not versions:
        return [], f"no authorized version of {document!r} is in scope"
    hits: list[Located] = []
    with engine._session_factory() as session:  # noqa: SLF001
        for version_id in versions:
            for chunk in load_chunks(session, version_id):
                at = _find(chunk.text, span)
                if at is not None:
                    hits.append(Located(span, chunk.chunk_id, at[0], at[1], _sentence(chunk.text, *at), "", document))
    if not hits:
        return [], f"{span!r} does not occur in a passage of {document!r}"
    resolved = {e.chunk_id: e for e in engine._resolver.resolve_many([h.chunk_id for h in hits[:3]])}  # noqa: SLF001
    out = [replace(h, citation=resolved[h.chunk_id].citation_label, ambiguous_in=len(hits)) for h in hits[:3] if h.chunk_id in resolved]
    return out, None if out else f"{span!r} could not be cited"


def _figure(text: str) -> Decimal | None:
    parsed = parse_amount(text)
    return None if parsed is None else parsed[0]


def compose(outcome: TableOutcome, components: Iterable[Component], engine, allowed_version_ids: Iterable[str]) -> Composition:
    """The outcome with the text components appended (and recorded), or unchanged with the reasons nothing was composed."""
    allowed = set(allowed_version_ids)
    items = list(components)
    problems: list[str] = []
    lines: list[str] = []
    records: list[dict] = []
    evidence = list(outcome.evidence)
    for item in items:
        located = []
        for span in item.texts:
            hits, why = locate(engine, item.document, span, allowed)
            if why:
                problems.append(why)
                break
            located.append(hits)
        else:
            if item.kind == "quote":
                hit = located[0]
                lines.append(f'- Stated in {item.document}: "{hit[0].quote}" ' + " ".join(h.citation for h in hit))
                records.append({"kind": "quote", "document": item.document, "text": item.texts[0],
                                "chunk_ids": [h.chunk_id for h in hit], "citations": [h.citation for h in hit]})
            elif item.kind == "figure_sum":
                values = [_figure(t) for t in item.texts]
                if any(v is None for v in values) or len(values) < 2:
                    problems.append("a term of the sum is not a figure")
                    continue
                total = sum(values, Decimal(0))  # type: ignore[arg-type]
                said = " + ".join(item.texts)
                lines.append(f"- {item.label or 'Total of figures stated in the text'}: {said} = {total:,f} "
                             "(the sum is computed by Docket from the printed figures)")
                for text, hit in zip(item.texts, located):
                    lines.append(f'  - {text}: "{hit[0].quote}" ' + " ".join(h.citation for h in hit))
                records.append({"kind": "figure_sum", "document": item.document, "terms": [
                    {"text": t, "number": format(v, "f"), "chunk_ids": [h.chunk_id for h in hit], "citations": [h.citation for h in hit]}
                    for t, v, hit in zip(item.texts, values, located)], "value": format(total, "f")})
            else:
                problems.append(f"unknown component kind {item.kind!r}")
    if problems or not records:
        return Composition(outcome, False, problems, records)
    chunk_ids = [c for r in records for c in (r.get("chunk_ids") or [cid for t in r.get("terms", []) for cid in t["chunk_ids"]])]
    evidence += [e for e in engine._resolver.resolve_many(list(dict.fromkeys(chunk_ids)))  # noqa: SLF001
                 if e.chunk_id not in {x.chunk_id for x in evidence}]
    answer = (outcome.answer or "").rstrip() + "\n\nText evidence (stated by the document, not calculated from a table):\n" + "\n".join(lines)
    record = {**outcome.record, "composition": records}
    return Composition(replace(outcome, answer=answer, record=record, evidence=evidence), True, [], records)


# --- production acquisition of the text a mixed question needs ----------------------------------------------------------
_SENTENCE_SPLIT = re.compile(r"(?<=[.;])\s+(?=[A-Z§(\"])")
_AMOUNT = r"[$€£]\s?\d[\d,]*(?:\.\d+)?"
_TWO_AMOUNTS = re.compile(rf"(?P<verb>\b[a-z]+(?:ed|s)\b)\s+(?P<a>{_AMOUNT})[^.;$]{{0,70}}?\s(?:and|plus)\s+(?P<b>{_AMOUNT})[^.;$]{{0,70}}?\s(?:to|for|from|in|during|into|by)\b")
_CLAUSES = re.compile(r",?\s+and\s+(?=(?:what|which|how|are|is|do|does|did|was|were|who|when|where|why|can|will)\b)|,\s+(?=(?:what|which|how|are|is|do|does|did|was|were)\b)", re.I)
_MIN_SHARED = 3
_MAX_SENTENCES = 3


def _stem(word: str) -> str:
    for suffix in ("ing", "ed", "es", "s"):
        if word.endswith(suffix) and len(word) - len(suffix) >= 4:
            word = word[: -len(suffix)]
            break
    return word[:-1] if len(word) > 4 and word[-1] == word[-2] else word


def _stems(text: str) -> set[str]:
    from docket.intelligence.tables.relevance import _terms

    return {_stem(w) for w in _terms(text)}


def _prose_sentences(text: str) -> list[str]:
    if text.lstrip().startswith("Sheet:") or " | Row: " in text[:200]:
        return []  # a spreadsheet row's own text
    lines = [ln for ln in str(text).splitlines() if ln.strip()]
    if lines and sum(ln.lstrip().startswith("|") for ln in lines) * 3 >= len(lines):
        return []  # a table's own rows are not prose
    flat = " ".join(str(text).split())
    return [s.strip() for s in _SENTENCE_SPLIT.split(flat) if 30 <= len(s.strip()) <= 600]


def propose(question: str, outcome: TableOutcome, evidence: Iterable, documents: set[str], table_words: set[str] = frozenset()) -> list[Component]:
    """The text a table answer still lacks, taken from passages retrieval already returned (authorized, in scope) and read back
    verbatim: the sentences that share at least three of the question's words the table answer does not already carry,
    chosen greedily so each adds new ones (at most three). Two amounts one sentence gives for the same act ("transferred $A ...
    and $B ... to") are added by code when the question asks about that act. Nothing is generated; the caller still has every
    span located and cited by `compose`."""
    from pathlib import PurePath

    asked = _stems(question)
    residual = asked - _stems(outcome.answer or "")
    new_words = residual - set(table_words)  # words neither the answer nor the tables' own text carry: the table cannot be what answers them
    if len(_CLAUSES.split(question)) < 2:
        return []  # one question: the table answers it or it does not; prose is added only for a further question asked alongside
    if len(residual) < _MIN_SHARED:
        return []
    pool: list[tuple[str, str, set[str]]] = []
    for item in evidence:
        name = PurePath(getattr(item, "source_display_name", "")).name
        if name not in documents:
            continue
        for sentence in _prose_sentences(item.text):
            pool.append((name, sentence, _stems(sentence)))
    if not pool:
        return []
    n = len(pool)
    weight = {w: math.log(1 + n / (1 + sum(w in s for _, _, s in pool))) for w in residual}
    left = set(residual)
    chosen: list[tuple[str, str, set[str]]] = []
    while left and len(chosen) < _MAX_SENTENCES:
        best = max(pool, key=lambda p: sum(weight[w] for w in left & p[2]), default=None)
        if best is None or len(left & best[2]) < _MIN_SHARED or not (left & best[2] & new_words):
            break
        chosen.append(best)
        left -= best[2]
    out: list[Component] = []
    for name, sentence, stems in chosen:
        span = sentence[:80].rsplit(" ", 1)[0] if len(sentence) > 80 else sentence
        two = _TWO_AMOUNTS.search(sentence)
        if two and _stem(two.group("verb")) in asked:
            out.append(Component("figure_sum", name, [two.group("a"), two.group("b")], f"Total of the amounts the document says were {two.group('verb')}"))
        else:
            out.append(Component("quote", name, [span]))
    return out


def support_text(question: str, outcome: TableOutcome, engine, allowed_version_ids: Iterable[str], evidence: Iterable) -> Composition | None:
    """The table outcome with its missing prose attached (see `propose`), or None when nothing was found or located."""
    if outcome.status != "answered":
        return None
    documents = {d.strip() for d in str(outcome.document or "").split(",") if d.strip()}
    for part in (outcome.record or {}).get("parts") or [outcome.record or {}]:
        doc = (part.get("table") or {}).get("document")
        if doc:
            documents.add(doc)
    words: set[str] = set()
    try:
        from docket.intelligence.tables.relevance import table_terms

        wanted = {(part.get("table") or {}).get("table_id") for part in (outcome.record or {}).get("parts") or [outcome.record or {}]}
        allowed = set(allowed_version_ids)
        for version_id, record in engine.records(allowed).items():
            for table in record["tables"]:
                if table["id"] in wanted:
                    words |= {_stem(w) for w in table_terms(table, tuple(engine.table_context(version_id, table, allowed)))}
    except Exception:  # noqa: BLE001 -- the table's own words only make the choice stricter
        words = set()
    components = propose(question, outcome, evidence, documents, words)
    if not components:
        return None
    composed = compose(outcome, components, engine, allowed_version_ids)
    return composed if composed.supported else None
