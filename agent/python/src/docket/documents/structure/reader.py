"""Minimal retrieval over structured records: a complete section or clause, or
the table rows with given values, each with the existing citable passages.

Authorization is the caller's scope and nothing wider: only the evidence versions
passed in are looked at, and of those only current versions of active sources.
Passages are returned by `EvidenceResolver`, so citations are the same ones
search produces.
"""

from __future__ import annotations

from docket.knowledge.retrieval.authorization import restrict_versions

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.orm import sessionmaker

from docket.core.db.models import KEYWORD_SERVABLE, EvidenceVersion, Source, SourceStatus
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.evidence.structure_store import load_structure
from docket.documents.parsing.structure import SCHEMA, SCHEMA_VERSION
from docket.documents.parsing.values import derive_value
from docket.knowledge.retrieval.resolver import EvidenceResolver, ResolvedEvidence
from docket.documents.structure.passages import link_passages, load_chunks, row_text, stored_passages

_COMPLETE = 0.999


@dataclass(frozen=True)
class SectionResult:
    evidence_version_id: str
    document: str
    section_id: str
    number: str | None
    title: str | None
    path: list[str]  # ancestors first, ending with this section
    basis: str  # "numbering" or "parser_heading"
    blocks: list[dict]  # the section's own and descendants' blocks, in order
    text: str  # their original text
    pages: list[int]
    evidence: list[ResolvedEvidence]
    complete: bool  # every block's text was found in the cited passages


@dataclass(frozen=True)
class RowResult:
    evidence_version_id: str
    document: str
    table_id: str
    row_id: str
    cells: list[dict]  # column, value as extracted, value_type, derived, locator
    split_across_pages: bool  # rejoined from two pages; an inference
    locator: dict
    pages: list[int]
    evidence: list[ResolvedEvidence]
    complete: bool

    @property
    def values(self) -> dict[str, object]:
        """Values by column name (a repeated name gets a number): as extracted,
        or rejoined for a row cut by a page break."""
        out: dict[str, object] = {}
        for cell in self.cells:
            name, count = cell["column"], 2
            while name in out:
                name, count = f"{cell['column']} ({count})", count + 1
            out[name] = cell.get("joined_value", cell["value"])
        return out


def _fold(value: object) -> str:
    return " ".join(("" if value is None else str(value)).split()).casefold()


def _matches(cell: dict, wanted: str) -> bool:
    """Exact on the whole value, or the same number or date written another way.
    Never partial and never approximate."""
    if _fold(cell.get("joined_value", cell["value"])) == _fold(wanted):
        return True
    asked, held = derive_value(wanted), cell.get("derived")
    if not asked or not held or asked["type"] != held["type"]:
        return False
    if asked["type"] == "date":
        return asked["date"] == held["date"]
    return (
        Decimal(asked["number"]) == Decimal(held["number"])
        and asked.get("percent", False) == held.get("percent", False)
        and asked.get("currency") in (None, held.get("currency"))
    )


class StructureReader:
    def __init__(self, session_factory: sessionmaker, store: ContentAddressedStore):
        self._session_factory = session_factory
        self._store = store
        self._resolver = EvidenceResolver(session_factory)

    def record(self, evidence_version_id: str, allowed_version_ids: Iterable[str]) -> dict | None:
        """The stored record, if the version is in scope, current and matches
        it. Passage references that no longer exist (the file was re-chunked)
        are linked again to the current chunks, in memory."""
        if evidence_version_id not in set(restrict_versions(allowed_version_ids)):
            return None
        with self._session_factory() as session:
            row = session.execute(
                select(EvidenceVersion.content_hash, EvidenceVersion.source_id)
                .join(Source, EvidenceVersion.source_id == Source.id)
                .where(EvidenceVersion.id == evidence_version_id)
                .where(Source.status == SourceStatus.ACTIVE)
                .where(EvidenceVersion.status.in_(KEYWORD_SERVABLE))
            ).first()
            if row is None:
                return None
            record = load_structure(self._store, evidence_version_id, SCHEMA_VERSION)
            if record is None or record.get("schema") != SCHEMA:
                return None
            identity = record["identity"]
            if (identity["content_hash"], identity["source_id"]) != tuple(row):
                return None
            chunks = load_chunks(session, evidence_version_id)
        if not stored_passages(record) <= {c.chunk_id for c in chunks}:
            link_passages(record, chunks)
        return record

    def _records(self, allowed_version_ids: Iterable[str]):
        allowed = set(allowed_version_ids)
        for version_id in sorted(allowed):
            record = self.record(version_id, allowed)
            if record is not None:
                yield version_id, record

    def sections(
        self, allowed_version_ids: Iterable[str], *, number: str | None = None, title: str | None = None
    ) -> list[SectionResult]:
        """Sections and clauses with this number ("2.5", "(a)", "3" for Article
        3) and/or containing this title, each whole: its continuation across
        passages and pages and everything nested in it. A number can occur more
        than once in a document; every occurrence is returned."""
        if not number and not title:
            raise ValueError("give a section number or title")
        wanted_number = (number or "").strip().rstrip(".")
        results = []
        for version_id, record in self._records(allowed_version_ids):
            by_id = {s["id"]: s for s in record["sections"]}
            for section in record["sections"]:
                if wanted_number and section["number"] != wanted_number:
                    continue
                if title and _fold(title) not in _fold(section["title"] or section["label"]):
                    continue
                results.append(self._section(version_id, record, section, by_id))
        return results

    def _section(self, version_id: str, record: dict, section: dict, by_id: dict) -> SectionResult:
        tables = {t["id"]: t for t in record["tables"]}
        blocks = [
            b for b in record["blocks"][section["first_block"] : section["end_block"]]
            if b["kind"] != "furniture"
        ]
        texts = [
            "\n".join(row_text(r, whole=True) for r in tables[b["table_id"]]["rows"]) if b["kind"] == "table" else b["text"]
            for b in blocks
        ]
        path, node = [], section
        while node is not None:
            path.append(" ".join(filter(None, (node["number"], node["title"]))) or node["label"])
            node = by_id.get(node["parent_id"])
        ids = list(dict.fromkeys(p for b in blocks for p in b["passages"]))
        return SectionResult(
            evidence_version_id=version_id, document=record["identity"]["file_name"],
            section_id=section["id"], number=section["number"], title=section["title"],
            path=path[::-1], basis=section["basis"], blocks=blocks, text="\n".join(texts),
            pages=sorted({loc["page"] for b in blocks for loc in b["locators"]}),
            evidence=self._resolver.resolve_many(ids),
            complete=all(b["coverage"] >= _COMPLETE for b in blocks),
        )

    def rows(
        self, allowed_version_ids: Iterable[str], *, where: Mapping[str, str], sheet: str | None = None
    ) -> list[RowResult]:
        """Every table row whose named columns hold exactly these values."""
        if not where:
            raise ValueError("give at least one column and value")
        results = []
        for version_id, record in self._records(allowed_version_ids):
            for table in record["tables"]:
                if sheet is not None and _fold(table.get("sheet")) != _fold(sheet):
                    continue
                names = {c["id"]: c for c in table["columns"]}
                wanted = []
                for column_name, value in where.items():
                    ids = {
                        c["id"] for c in table["columns"]
                        if _fold(column_name) in (_fold(c["name"]), _fold((c["header_path"] or [None])[-1]))
                    }
                    wanted.append((ids, value))
                if not all(ids for ids, _ in wanted):
                    continue
                for row in table["rows"]:
                    if all(
                        any(c["column_id"] in ids and _matches(c, value) for c in row["cells"])
                        for ids, value in wanted
                    ):
                        results.append(self._row(version_id, record, table, row, names))
        return results

    def _row(self, version_id: str, record: dict, table: dict, row: dict, names: dict) -> RowResult:
        evidence = self._resolver.resolve_many(list(dict.fromkeys(row["passages"])))
        # A row is cited with its headings: add the heading passage when the
        # row's own passages do not already show them.
        headings = [c["header_path"][-1] for c in table["columns"] if c["header_path"]]
        shown = _fold(" ".join(e.text for e in evidence))
        if table["header_passages"] and not all(_fold(h) in shown for h in headings):
            extra = [i for i in table["header_passages"] if i not in row["passages"]]
            evidence = self._resolver.resolve_many(list(dict.fromkeys(extra))) + evidence
        cells = [
            {**c, "column": names[c["column_id"]]["name"]} for c in row["cells"]
        ]
        continued = row.get("continued", [])
        pages = [row["locator"].get("page"), *(c.get("page") for c in continued)]
        return RowResult(
            evidence_version_id=version_id, document=record["identity"]["file_name"],
            table_id=table["id"], row_id=row["id"], cells=cells, split_across_pages=bool(continued),
            locator=row["locator"], pages=sorted({p for p in pages if p is not None}), evidence=evidence,
            complete=row["coverage"] >= _COMPLETE,
        )
