"""Links structured blocks and rows to the existing evidence passages (chunks).

Citations stay exactly what they are: this only records which stored chunks hold
a block's or row's text. Spreadsheet and CSV rows are matched by the locator the
chunk already carries; document text is matched by its words, in reading order.
``coverage`` is the share that could be matched; anything below 1 is reported,
never filled in by guessing.
"""

from __future__ import annotations

from docket.knowledge.retrieval.authorization import permits

import html
import json
import re
from collections import defaultdict
from dataclasses import dataclass

from sqlalchemy import select
from sqlalchemy.orm import Session

from docket.core.db.models import Chunk, EvidenceUnit

_WORD_RE = re.compile(r"\w+")
_SHINGLE = 6
# How far from the previous match a short block or row may be found. A short
# phrase found only further away is accepted when it occurs in one chunk only.
_BEHIND, _AHEAD = 3, 30


def words_of(text: str) -> list[str]:
    return [w.casefold() for w in _WORD_RE.findall(html.unescape(text or ""))]


@dataclass(frozen=True)
class StoredChunk:
    chunk_id: str
    ordinal: int
    text: str
    locator: dict


def load_chunks(session: Session, evidence_version_id: str) -> list[StoredChunk]:
    if not permits(evidence_version_id):
        return []
    rows = session.execute(
        select(Chunk.id, Chunk.ordinal, Chunk.text, EvidenceUnit.locator_json)
        .join(EvidenceUnit, Chunk.evidence_unit_id == EvidenceUnit.id)
        .where(Chunk.evidence_version_id == evidence_version_id)
        .order_by(Chunk.ordinal, Chunk.id)
    ).all()
    return [StoredChunk(i, o, t, json.loads(loc) if loc else {}) for i, o, t, loc in rows]


class _TextIndex:
    def __init__(self, chunks: list[StoredChunk]):
        self.chunks = chunks
        self.words = [words_of(c.text) for c in chunks]
        self.joined = [f" {' '.join(w)} " for w in self.words]
        self.shingles: dict[tuple, set[int]] = defaultdict(set)
        for index, words in enumerate(self.words):
            for start in range(len(words) - _SHINGLE + 1):
                self.shingles[tuple(words[start : start + _SHINGLE])].add(index)
        self.cursor = 0  # chunk position of the last confident match

    def find(self, text: str) -> tuple[list[str], float]:
        """``(chunk ids, share of the words found)`` for one block or row."""
        wanted = words_of(text)
        if not wanted:
            return [], 1.0
        if len(wanted) < _SHINGLE:
            return self._find_short(wanted)
        covered: dict[int, set[int]] = defaultdict(set)
        for start in range(len(wanted) - _SHINGLE + 1):
            for index in self.shingles.get(tuple(wanted[start : start + _SHINGLE]), ()):
                covered[index].update(range(start, start + _SHINGLE))
        self._add_edges(wanted, covered)
        remaining, chosen = set(range(len(wanted))), []
        while remaining:
            best = max(
                covered, default=None,
                key=lambda i: (len(covered[i] & remaining), -abs(i - self.cursor), -i),
            )
            if best is None or not covered[best] & remaining:
                break
            remaining -= covered.pop(best)
            chosen.append(best)
        chosen.sort()
        if chosen:
            self.cursor = chosen[-1]
        return [self.chunks[i].chunk_id for i in chosen], round(1 - len(remaining) / len(wanted), 4)

    def _add_edges(self, wanted: list[str], covered: dict[int, set[int]]) -> None:
        """Where chunks do not overlap, a few words of a block can end one chunk
        or begin the next, too few to match on their own."""
        for index in list(covered):
            for neighbour, at_start in ((index - 1, True), (index + 1, False)):
                if not 0 <= neighbour < len(self.chunks):
                    continue
                words = self.words[neighbour]
                for size in range(min(_SHINGLE - 1, len(wanted)), 0, -1):
                    if at_start and words[-size:] == wanted[:size]:
                        covered[neighbour].update(range(size))
                        break
                    if not at_start and words[:size] == wanted[-size:]:
                        covered[neighbour].update(range(len(wanted) - size, len(wanted)))
                        break

    def _find_short(self, wanted: list[str]) -> tuple[list[str], float]:
        phrase = f" {' '.join(wanted)} "
        found = [i for i, text in enumerate(self.joined) if phrase in text]
        near = [i for i in found if self.cursor - _BEHIND <= i <= self.cursor + _AHEAD]
        if near:
            best = min(near, key=lambda i: (i < self.cursor, abs(i - self.cursor)))
        elif len(found) == 1:
            best = found[0]
        else:
            return [], 0.0
        return [self.chunks[best].chunk_id], 1.0


def row_text(row: dict, *, whole: bool = False) -> str:
    """A table row as the chunker wrote it: a merged cell repeats across the
    columns it spans. ``whole`` includes what a page break cut off."""
    parts: list[str] = []
    for cell in row["cells"]:
        value = cell.get("joined_value", cell["value"]) if whole else cell["value"]
        parts += ["" if value is None else str(value)] * cell.get("column_span", 1)
    return " ".join(parts)


def _link_row(index: "_TextIndex", row: dict, header: str, order: dict[str, int]) -> None:
    ids, coverage = index.find(row_text(row))
    for number in range(len(row.get("continued", []))):
        rest = " ".join(
            c["continuation"][number]["value"] for c in row["cells"]
            if len(c.get("continuation", [])) > number
        )
        # The cut-off words follow the repeated headings on the next page;
        # alone they are often too little to place.
        more, score = index.find(f"{header} {rest}")
        ids, coverage = [*ids, *more], min(coverage, score)
    row["passages"], row["coverage"] = _ordered(ids, order), coverage


def _ordered(ids, order: dict[str, int]) -> list[str]:
    return sorted(set(ids), key=order.__getitem__)


def link_document(record: dict, chunks: list[StoredChunk]) -> None:
    index = _TextIndex(chunks)
    order = {c.chunk_id: c.ordinal for c in chunks}
    for block in record["blocks"]:
        if block["kind"] == "furniture":
            block["passages"], block["coverage"] = [], 1.0
        elif block["kind"] != "table":
            block["passages"], block["coverage"] = index.find(block["text"])
        else:
            table = next(t for t in record["tables"] if t["id"] == block["table_id"])
            header = " ".join(c["header_path"][-1] if c["header_path"] else "" for c in table["columns"])
            table["header_passages"] = index.find(header)[0] if words_of(header) else []
            scores = []
            for row in table["rows"]:
                _link_row(index, row, header, order)
                scores.append(row["coverage"])
            block["passages"] = _ordered(
                [*table["header_passages"], *(p for r in table["rows"] for p in r["passages"])], order
            )
            block["coverage"] = round(sum(scores) / len(scores), 4) if scores else 1.0


def link_workbook(record: dict, chunks: list[StoredChunk]) -> None:
    by_row: dict[tuple[str, int], list[str]] = defaultdict(list)
    for chunk in chunks:
        sheet, cells = chunk.locator.get("sheet"), chunk.locator.get("range")
        number = re.search(r"\d+", cells or "")
        if sheet is not None and number:
            by_row[sheet, int(number.group())].append(chunk.chunk_id)
    for table in record["tables"]:
        table["header_passages"] = []  # each row passage repeats its headings
        for row in table["rows"]:
            row["passages"] = by_row.get((table["sheet"], row["locator"]["row"]), [])
            row["coverage"] = 1.0 if row["passages"] else 0.0


def csv_columns(locator: dict) -> list:
    """The columns a CSV passage holds: a row passage lists them; a library indexed earlier has one cell per passage."""
    return locator.get("columns") or ([locator["column"]] if "column" in locator else [])


def link_csv(record: dict, chunks: list[StoredChunk]) -> None:
    by_cell: dict[tuple[int, int], list[str]] = defaultdict(list)
    for chunk in chunks:
        if "record" in chunk.locator:
            for column in csv_columns(chunk.locator):
                by_cell[chunk.locator["record"], column].append(chunk.chunk_id)
    for table in record["tables"]:
        table["header_passages"] = []
        if table["header_basis"] == "first_record":
            table["header_passages"] = list(dict.fromkeys(
                p for column in table["columns"] for p in by_cell.get((int(table.get("header_record") or 1), column["index"] + 1), [])
            ))
        for row in table["rows"]:
            filled = [c for c in row["cells"] if str(c["value"]).strip()]
            found = [by_cell.get((c["locator"]["record"], c["locator"]["column"]), []) for c in filled]
            row["passages"] = list(dict.fromkeys(p for ids in found for p in ids))
            row["coverage"] = round(sum(map(bool, found)) / len(filled), 4) if filled else 1.0


def link_passages(record: dict, chunks: list[StoredChunk]) -> None:
    """(Re)link every block and row of ``record`` to ``chunks``."""
    {"document": link_document, "workbook": link_workbook, "csv": link_csv}[record["kind"]](record, chunks)


def stored_passages(record: dict) -> set[str]:
    found: set[str] = set()
    for block in record["blocks"]:
        found.update(block.get("passages", []))
    for table in record["tables"]:
        found.update(table.get("header_passages", []))
        for row in table["rows"]:
            found.update(row.get("passages", []))
    return found
