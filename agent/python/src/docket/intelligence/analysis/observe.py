"""Read-only evidence selection and analysis for the agent kernel. No model is called.

Two questions are answered from stored, current, servable content only:

* does the library hold evidence about these words (`coverage`)? and
* what can be computed or quoted from a document (`observations`, `conditions`)?

Every figure comes from a stored table cell and is computed with `Decimal`; every sentence is quoted as stored. Each
item names the passages it rests on so the caller can cite and later revalidate them. Nothing here infers a cause,
calls a difference "profit", or fills a missing value.
"""

from __future__ import annotations

import re
from decimal import ROUND_HALF_UP, Decimal
from pathlib import Path

from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.documents.structure.passages import load_chunks
from docket.intelligence.tables.units import cell_text, parse_amount

TABULAR_SUFFIXES = (".csv", ".tsv", ".xlsx", ".xlsm", ".xls")
_STOP = frozenset(
    "what which when where who why how is are was were the a an of in on for to me my our your you i we can could would should "
    "please tell give show explain about with do does did much many be have has had any some there from between okay so well now "
    "just actually us am if or and like that this these those it its their his her they them than then take takes need needs".split())
_WORD = re.compile(r"[^\W_]+", re.UNICODE)
_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z0-9\"'(])|\n+")
_PERIOD = re.compile(
    r"^(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)[a-z]*(?:[ -]\d{2,4})?|q[1-4](?:[ -]?\d{2,4})?|(?:19|20)\d\d(?:-\d\d){0,2}|week \d+)$",
    re.I)
_CONDITIONS = (
    ("exception", re.compile(r"\b(unless|except|however|forfeits?|excluding|does not apply|otherwise)\b", re.I)),
    ("deadline", re.compile(
        r"\bscheduled (for|on)\b|\b(by|within|before|no later than|due|expires?|until|deadline)\b[^.]*\b(\d|monday|tuesday|wednesday|thursday|friday|"
        r"saturday|sunday|january|february|march|april|may|june|july|august|september|october|november|december|day|week|month)"
        r"|\b(\d+|one|two|three|four|five|six|seven|fourteen|twenty|thirty|sixty|ninety)([- ]\w+)? (days?|weeks?|months?)('|’)? (of )?(written )?notice",
        re.I)),
    ("obligation", re.compile(r"\b(must|shall|is required|are required|is responsible|are responsible|provides?|keeps?|pays?|payable|agrees? to)\b", re.I)),
    ("condition", re.compile(r"\b(if|when|provided that|subject to|in the event)\b", re.I)),
)
_COSTLIKE = re.compile(r"\b(cost|costs|expense|expenses|spend|spending)\b", re.I)
_REVENUELIKE = re.compile(r"\b(revenue|sales|income|takings)\b", re.I)
_UNUSUAL_MIN_ROWS = 6
_MAX_DOCUMENTS = 50
_MAX_CHUNKS = 400
_MAX_ITEMS = 40


def stems(text: str) -> set[str]:
    return {w[:5] for w in (m.group(0).casefold() for m in _WORD.finditer(text or "")) if len(w) > 2 and w not in _STOP}


def _show(value: Decimal) -> str:
    text = format(value.normalize(), "f")
    return "0" if text in ("-0", "") else text


def _percent(change: Decimal, base: Decimal) -> str:
    return _show((change / abs(base) * 100).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)) + "%"


class Analyst:
    def __init__(self, session_factory, table_engine):
        self._session_factory = session_factory
        self._tables = table_engine
        self._resolver = EvidenceResolver(session_factory)

    # -- what is in scope -------------------------------------------------------------------------------------------
    def _documents(self, ids):
        from docket.knowledge.sources.documents import current_documents

        wanted = None if ids is None else set(ids)
        docs = [d for d in current_documents(self._session_factory)
                if d.available and (wanted is None or d.document_id in wanted)]
        return sorted(docs, key=lambda d: (Path(d.path).name.casefold(), d.document_id))[:_MAX_DOCUMENTS]

    def _chunks(self, version_id: str):
        with self._session_factory() as session:
            return load_chunks(session, version_id)[:_MAX_CHUNKS]

    def _tables_of(self, version_id: str) -> list[dict]:
        record = self._tables.records([version_id]).get(version_id)
        return record["tables"] if record else []

    def citations(self, chunk_ids: list[str]) -> list[dict]:
        out = []
        for e in self._resolver.resolve_many(list(dict.fromkeys(chunk_ids))):
            out.append({"label": e.citation_label, "source_display_name": e.source_display_name, "chunk_id": e.chunk_id,
                        "excerpt": e.text[:400], "source_id": e.source_id, "document_id": e.document_id, "evidence_version_id": e.evidence_version_id})
        return out

    # -- does the library hold evidence about these words ------------------------------------------------------------
    def coverage(self, query: str, ids=None) -> list[dict]:
        """Per document, the largest share of the query's subject words found together in one passage (or, for a table,
        in its name, headings and row labels). The document name counts towards each of its passages."""
        wanted = stems(query)
        if not wanted:
            return []
        out = []
        for doc in self._documents(ids):
            name = Path(doc.path).name
            titled = stems(Path(doc.path).stem.replace("-", " ").replace("_", " "))
            tabular = Path(doc.path).suffix.lower() in TABULAR_SUFFIXES
            if tabular:
                words = set(titled)
                for table in self._tables_of(doc.version_id):
                    words |= stems(" ".join(c["name"] for c in table["columns"]))
                    words |= stems(" ".join(cell_text(r["cells"][0]) for r in table["rows"] if r["cells"]))
                best = wanted & words
            else:
                best = wanted & titled
                for chunk in self._chunks(doc.version_id):
                    found = wanted & (titled | stems(chunk.text))
                    if len(found) > len(best):
                        best = found
            out.append({"document_id": doc.document_id, "name": name, "tabular": tabular, "matched": len(best),
                        "wanted": len(wanted), "title_matched": len(wanted & titled)})
        return out

    # -- observations and quoted conditions --------------------------------------------------------------------------
    def analyze(self, ids=None) -> list[dict]:
        out = []
        for doc in self._documents(ids):
            tables = self._tables_of(doc.version_id)
            tabular = Path(doc.path).suffix.lower() in TABULAR_SUFFIXES
            entry = {"document_id": doc.document_id, "name": Path(doc.path).name, "version_id": doc.version_id,
                     "tabular": tabular, "items": [], "possible": []}
            for table in tables:
                self._observe(table, entry)
            if not tabular:
                self._conditions(doc.version_id, entry)
            entry["items"] = entry["items"][:_MAX_ITEMS]
            entry["sentences"] = entry.get("sentences", [])[:_MAX_ITEMS * 2]
            used = [c for item in entry["items"] + entry["sentences"] for c in item["chunk_ids"]]
            by_id = {c["chunk_id"]: c for c in self.citations(used)} if used else {}
            entry["citations"] = list(by_id.values())
            out.append(entry)
        return out

    def _conditions(self, version_id: str, entry: dict) -> None:
        seen = set()
        for chunk in self._chunks(version_id):
            for sentence in _SENTENCE.split(chunk.text):
                sentence = " ".join(sentence.split()).strip()
                if not 12 <= len(sentence) <= 400 or sentence.startswith("#") or sentence in seen:
                    continue
                # Every sentence, for setting a document beside a message: "the budget is 2,400" states no condition.
                entry.setdefault("sentences", []).append({"text": sentence, "chunk_ids": [chunk.chunk_id]})
                kinds = [kind for kind, pattern in _CONDITIONS if pattern.search(sentence)]
                if not kinds:
                    continue
                seen.add(sentence)
                entry["items"].append({"kind": kinds[0], "also": kinds[1:], "text": sentence, "chunk_ids": [chunk.chunk_id]})
        if entry["items"]:
            entry["possible"].append("list the deadlines, obligations and exceptions")

    def _observe(self, table: dict, entry: dict) -> None:
        columns, rows = table["columns"], table["rows"]
        if len(columns) < 2 or not rows:
            return
        by_row = [{c["column_id"]: c for c in r["cells"]} for r in rows]
        label_column = columns[0]
        labels = [cell_text(r.get(label_column["id"])).strip() for r in by_row]
        ordered = len(rows) > 1 and all(_PERIOD.match(x) for x in labels if x)
        headings = list(table.get("header_passages") or [])

        def cite(*indexes: int) -> list[str]:
            return list(dict.fromkeys([p for i in indexes for p in rows[i]["passages"]] + headings))

        def add(kind: str, text: str, indexes, values) -> None:
            entry["items"].append({"kind": kind, "text": text, "chunk_ids": cite(*indexes), "values": [_show(v) for v in values]})

        numeric: list[tuple[str, dict[int, Decimal]]] = []
        for column in columns[1:]:
            raw = [cell_text(r.get(column["id"])).strip() for r in by_row]
            parsed = {i: p[0] for i, p in ((i, parse_amount(t)) for i, t in enumerate(raw) if t) if p is not None}
            filled = sum(1 for t in raw if t)
            if not filled or len(parsed) < max(2, int(filled * 0.8)):
                continue
            name = column["name"]
            numeric.append((name, parsed))
            missing = [i for i in range(len(rows)) if i not in parsed]
            if missing:
                add("missing", f"{name} has no usable value for {', '.join(labels[i] or f'row {i + 1}' for i in missing)}.", missing, [])
            if len(parsed) < 2:
                continue
            high, low = max(parsed, key=parsed.get), min(parsed, key=parsed.get)
            if parsed[high] != parsed[low]:
                add("extremes", f"{name} was highest for {labels[high]} ({_show(parsed[high])}) and lowest for "
                    f"{labels[low]} ({_show(parsed[low])}).", [high, low], [parsed[high], parsed[low]])
            if not ordered:
                continue
            order = sorted(parsed)
            values = [parsed[i] for i in order]
            first, last, before = order[0], order[-1], order[-2]
            change = parsed[last] - parsed[first]
            pct = f", {_percent(change, parsed[first])}" if parsed[first] else ""
            word = "rose" if change > 0 else "fell" if change < 0 else "was unchanged"
            steady = len(values) > 2 and (all(b > a for a, b in zip(values, values[1:])) or all(b < a for a, b in zip(values, values[1:])))
            add("trend", f"{name} {word} from {_show(parsed[first])} in {labels[first]} to {_show(parsed[last])} in "
                f"{labels[last]} ({'+' if change > 0 else ''}{_show(change)}{pct})"
                f"{', moving the same way every period' if steady else ''}.", [first, last], [parsed[first], parsed[last], change])
            if len(order) > 2:
                step = parsed[last] - parsed[before]
                pct = f", {_percent(step, parsed[before])}" if parsed[before] else ""
                add("latest_change", f"{name} changed by {'+' if step > 0 else ''}{_show(step)}{pct} from {labels[before]} to "
                    f"{labels[last]}.", [before, last], [parsed[before], parsed[last], step])
            if len(values) >= _UNUSUAL_MIN_ROWS:
                middle = sorted(values)[len(values) // 2]
                spread = sorted(abs(v - middle) for v in values)[len(values) // 2]
                for i in order:
                    if spread and abs(parsed[i] - middle) > spread * 4:
                        add("unusual", f"{name} for {labels[i]} ({_show(parsed[i])}) is far from the typical value "
                            f"({_show(middle)}).", [i], [parsed[i], middle])
            entry["possible"].append(f"how {name} changes by {label_column['name']}")

        repeated: dict[str, int] = {}
        for i, label in enumerate(labels):
            j = repeated.setdefault(label.casefold(), i)
            if label and j != i:
                for name, parsed in numeric:
                    if i in parsed and j in parsed and parsed[i] != parsed[j]:
                        add("conflict", f"{label} appears twice with different {name}: {_show(parsed[j])} and "
                            f"{_show(parsed[i])}.", [j, i], [parsed[j], parsed[i]])

        revenue = next((c for c in numeric if _REVENUELIKE.search(c[0])), None)
        cost = next((c for c in numeric if _COSTLIKE.search(c[0])), None)
        if revenue and cost and ordered:
            both = sorted(set(revenue[1]) & set(cost[1]))
            if len(both) >= 2:
                first, last = both[0], both[-1]
                gaps = [revenue[1][i] - cost[1][i] for i in (first, last)]
                add("relation", f"{revenue[0]} less {cost[0]} was {_show(gaps[0])} in {labels[first]} and {_show(gaps[1])} in "
                    f"{labels[last]}. That is only the difference between these two columns; the file does not say it is profit.",
                    [first, last], gaps)
                if revenue[1][first] and cost[1][first]:
                    a = _percent(revenue[1][last] - revenue[1][first], revenue[1][first])
                    b = _percent(cost[1][last] - cost[1][first], cost[1][first])
                    add("relation", f"Between {labels[first]} and {labels[last]}, {revenue[0]} changed by {a} and {cost[0]} by {b}.",
                        [first, last], [])
                entry["possible"].append(f"how {revenue[0]} moves against {cost[0]}")
        if len(numeric) >= 2:
            entry["possible"].append(f"{numeric[0][0]} against {numeric[1][0]}")
