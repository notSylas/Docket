"""Executes one validated table plan, exactly, or refuses.

Values come only from structured records of the versions the caller may search
(`StructureReader` checks scope, currency of the version, source state and
content hash). Arithmetic is `Decimal`. Nothing is converted, filled in,
skipped or guessed: anything that would require it is a `Refusal`.

Verification of a result:

- ``verified``: spreadsheet and CSV values read from the indexed file; PDF
  values that the page's own text layer shows in the same place.
- ``inferred``: a single value from a PDF row Docket rebuilt or relabelled.
- ``unchecked``: a single value that could not be compared with the page.

Totals, counts and row lists are only ever ``verified``; anything less refuses
them.
"""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass, field
from decimal import ROUND_HALF_UP, Decimal, localcontext

from sqlalchemy.orm import sessionmaker

from docket.knowledge.evidence.originals import read_original_bytes
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.retrieval.resolver import EvidenceResolver, ResolvedEvidence
from docket.core.db.models import EvidenceVersion
from docket.documents.structure.passages import csv_columns, load_chunks
from docket.documents.structure.reader import StructureReader
from docket.intelligence.tables import adjust, executor, integrity, semantics
from docket.knowledge.retrieval.authorization import restrict_versions
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.periods import aggregate_rows
from docket.intelligence.tables.plan import (
    RowAggregate,
    Aggregate, ColumnsSum, Count, ExtremumLookup, Filter, GroupBy, Lookup, Pairwise, Plan, Select, parse_plan,
)
from docket.intelligence.tables.units import (
    Number, Unit, accounting_prefix, cell_text, common_unit, describe_row, fold, is_label_column, is_missing, parse_amount,
    UnitInfo, declared_statements, display_unit, missing_kind, parse_amount, quantity, read_date, read_number, strip_accounting_prefix, unit_columns, unit_info as _unit_info_for,
)
from docket.documents.parsing.values import derive_value

VERIFIED, INFERRED, UNCHECKED = "verified", integrity.INFERRED, integrity.UNCHECKED
MAX_LISTED_ROWS = 50
MAX_OPERATION_ROWS = 10_000
MAX_CHECKED_PDF_ROWS = 2_000  # the page checks compare rows with one another
MAX_CITED_PASSAGES = 20


@dataclass(frozen=True)
class Operand:
    """One cell that went into a result, exactly as the file has it."""

    role: str  # "value", "left", "right", "listed"
    row_id: str
    column_id: str
    column: str
    original: str | None  # None: the cell is empty or absent
    number: str | None
    unit: str | None
    locator: dict
    chunk_ids: tuple[str, ...]
    unit_info: dict | None = None  # what the source states about the unit and where (only with `unit_provenance`)
    adjustment: dict | None = None  # INT-04: a stated update to this cell: original, steps, evidence, and whether it was applied

    def to_record(self) -> dict:
        return {**self.__dict__, "chunk_ids": list(self.chunk_ids)}


def _csv_row(chunk) -> bool:
    return "record" in chunk.locator and "columns" in chunk.locator


@dataclass(frozen=True)
class OperationResult:
    plan: Plan
    table: dict  # table_id, document, sheet, evidence_version_id, content_hash
    operation: str
    value: str | None  # the computed value, a count, or None for lookup/filter
    unit: str | None
    relation: str | None  # compare only: "greater", "less" or "equal"
    rounded: str | None  # the value as shown, when it had to be rounded
    row_ids: list[str]  # rows the result rests on, in table order
    row_labels: dict[str, str]  # "<first column>: <value>", to name a row in words
    operands: list[Operand]
    verification: str
    notes: list[str]
    evidence: list[ResolvedEvidence] = field(default_factory=list)  # first `MAX_CITED_PASSAGES`
    evidence_complete: bool = True  # every operand's passage is in `evidence`
    groups: list[dict] = field(default_factory=list)  # grouped aggregation: one entry per group the result names
    answer_status: str = "complete"  # "partial": a stated update to a figure used here was not applied
    revision: dict | None = None  # INT-04: the as-of selection and every update the document states for this table
    execution: dict | None = None  # the Rust core's check of the arithmetic (only when `rust_execution` is not "python")
    authorized: tuple[str, ...] = ()  # the versions this result was allowed to read; not serialised

    def to_record(self) -> dict:
        return {**({"groups": self.groups} if self.groups else {}), **({"revision": self.revision} if self.revision else {}),
            **({"rust_execution": self.execution} if self.execution else {}),
            "operation": self.operation, "plan": self.plan.model_dump(), "table": self.table,
            "filters": [f.model_dump(exclude_none=True) for f in _all_filters(self.plan)],
            "operands": [o.to_record() for o in self.operands], "row_ids": self.row_ids,
            "result": self.value, "unit": self.unit, "relation": self.relation, "rounded": self.rounded,
            "quantity": quantity(self.rounded or self.value, self.unit,
                                 next((o.unit_info for o in self.operands if o.unit_info and o.unit_info["sources"]), None)
                                 or ({"sources": [{"scope": "column", "origin": "column heading", "text": self.operands[0].column}]}
                                     if self.operands and self.unit not in (None, "no stated unit") else None)),
            "verification": self.verification, "notes": self.notes,
        }


def _unit_left_out(table: dict, columns: list[dict], operands: list, unit) -> str | None:
    """A figure with no unit although the table's own declarations state a scale, currency or measure for its column (or
    two statements disagree): the number may be right, the answer is not complete."""
    if str(unit or "no stated unit") != "no stated unit":
        return None
    by_id = {c["id"]: c for c in columns}
    for o in operands:
        if o.unit not in (None, "no stated unit") or o.unit_info and o.unit_info["status"] == "not_stated":
            continue
        parsed = parse_amount(o.original or "")
        column = by_id.get(o.column_id)
        if parsed is None or parsed[2] or column is None:  # not a figure, or a percentage
            continue
        for statement in declared_statements(table, column):
            found = [*statement["currency"], *statement["scale"], *statement["measure"]]
            if found:
                return " ".join(found)
    return None


def plan_filters_of(plan: Plan) -> list[Filter]:
    return [] if isinstance(plan, Pairwise) else list(getattr(plan, "filters", []))


def _all_filters(plan: Plan) -> list[Filter]:
    if isinstance(plan, Pairwise):
        return [*plan.left.filters, *plan.right.filters]
    return list(plan.filters)


@dataclass
class _Context:
    """One table of one record, with what an operation needs to read it."""

    version_id: str
    record: dict
    table: dict
    chunks: dict  # chunk id -> StoredChunk
    pages: integrity.PageText | None = None
    problem: str | None = None  # what is known to be wrong with the table's structure
    figures: bool = False  # a lookup reads each cell as a number with its unit (several tables combined by code)
    temporal_normalization: bool = False
    overlay: "adjust.RevisionOverlay | None" = None  # INT-04: updates the document states for this table
    as_of: str | None = None  # "revised" | "original" | None (the question did not say)
    logged: dict = field(default_factory=dict)  # (row id, column id) -> adjustment record of a cell read through the overlay
    pending: dict = field(default_factory=dict)  # same, for cells whose update was NOT applied
    allowed: tuple[str, ...] = ()  # the authorized versions of this request
    question: str = ""  # what was asked; what the Rust core checks the operands against

    @property
    def is_pdf(self) -> bool:
        return self.record["kind"] == "document" and self.record["identity"]["file_name"].lower().endswith(".pdf")

    def column(self, name: str) -> dict:
        by_id = [c for c in self.table["columns"] if c["id"] == name]
        if by_id:
            return by_id[0]
        wanted = fold(name)
        found = [
            c for c in self.table["columns"]
            if wanted in (fold(c["name"]), fold((c["header_path"] or [None])[-1]))
        ]
        exact = [c for c in found if fold(c["name"]) == wanted]
        if len(exact) == 1:
            return exact[0]  # the whole name beats a column that only ends with it
        if not found:
            raise Refusal("unknown_column", f"the table has no column {name!r}")
        if len(found) > 1:
            raise Refusal(
                "ambiguous_column", f"more than one column is headed {name!r}", column_ids=[c["id"] for c in found]
            )
        return found[0]

    def sheet_units(self, row: dict) -> list[str]:
        if self.record["kind"] != "workbook":
            return []
        lines: list[str] = []
        for chunk_id in row["passages"]:
            context = self.chunks[chunk_id].locator.get("context") if chunk_id in self.chunks else None
            lines += [c for c in context or [] if isinstance(c, str)]
        return lines

    def raw_number(self, column: dict, row: dict, qualifiers: list[dict]) -> Number:
        return read_number(
            self.table, column, row, _cell(row, column), sheet_units=self.sheet_units(row),
            qualifiers=[q for q in qualifiers if q["id"] != column["id"]],
        )

    def number(self, column: dict, row: dict, qualifiers: list[dict]) -> Number:
        base = self.raw_number(column, row, qualifiers)
        if not self.overlay or not self.overlay.touches(row, column):
            return base
        try:
            revised = self.overlay.revised(row, column, base)
        except Refusal as refusal:
            if self.as_of == "revised":
                raise
            self.overlay.refused.append((next(a for a in self.overlay.adjustments if a.column_id == column["id"]), refusal.message))
            return base
        if revised is None:
            return base
        record = {
            "original_number": format(revised.original, "f"), "revised_number": format(revised.value, "f"),
            "derived_total": revised.derived_total, "steps": [s.to_record() for s in revised.steps],
        }
        if self.as_of == "revised":
            self.logged[row["id"], column["id"]] = {**record, "applied": True}
            return Number(revised.value, base.unit)
        self.pending[row["id"], column["id"]] = {**record, "applied": False}
        return base


def _cell(row: dict, column: dict) -> dict | None:
    return next((c for c in row["cells"] if c["column_id"] == column["id"]), None)


# A sheet may mark the sub-parts of a list with a leading dot (".Texas" under "South"). Only that marker, and
# only in front of a letter, is ignored when a text value is compared; the stored cell text is never changed.
_SUBPART_MARK = re.compile(r"^[\s.]+(?=[^\W\d_])")
_PATH_COLON = re.compile(r"\s*:(?=\s*/|\s*$)")


def _label_key(text: str) -> str:
    return fold(_SUBPART_MARK.sub("", text))


def _path_key(parts: list[str]) -> str:
    """A parent / label path in one comparable form: "Parent: / Label" and "Parent / Label" are the same."""
    return _PATH_COLON.sub("", fold(" / ".join(_SUBPART_MARK.sub("", p) for p in parts)))


def _first_text_column(table: dict, column: dict) -> bool:
    """The leftmost column that holds text: a line-number column to its left (all numbers) does not make it a value column."""
    first = {}
    for row in table["rows"][:60]:
        for cell in row["cells"]:
            if cell.get("value_type", "text") == "text" and cell.get("value") not in (None, ""):
                first.setdefault(cell["column_id"], True)
    left = [c for c in table["columns"] if c["id"] in first]
    return bool(left) and min(left, key=lambda c: c.get("index", 0))["id"] == column["id"]


def _same_value(ctx: _Context, column: dict, row: dict, cell: dict, wanted: str) -> bool:
    held = cell_text(cell)
    if ctx.temporal_normalization:
        from docket.intelligence.tables.temporal import equivalent

        if equivalent(held, wanted, both_labels=True):
            return True
    if fold(held) == fold(wanted):
        return True
    if cell.get("value_type", "text") == "text":
        if _label_key(held) == _label_key(wanted) and _label_key(held):
            return True
        # "Equals: Personal saving" is the row "Personal saving"; "Less: X" and "Plus: X" stay different rows.
        if (
            accounting_prefix(held) and not accounting_prefix(wanted)
            and _label_key(strip_accounting_prefix(held)) == _label_key(wanted) and _label_key(wanted)
        ):
            return True
    parents = (row.get("context") or {}).get("path")
    if (
        parents and (is_label_column(column) or _first_text_column(ctx.table, column)) and " / " in wanted and cell.get("value_type", "text") in ("text", "number")
        and any(_path_key([*parents, held][-n:]) == _path_key([wanted]) for n in range(2, len(parents) + 2))
    ):
        return True  # a row named with its parent: "Parent: / Label" (a year label under "Annual Totals" is a number)
    asked_date = derive_value(wanted)
    if asked_date and asked_date["type"] == "date":
        if cell.get("value_type") == "date":
            return held in (asked_date["date"], f"{asked_date['date']}T00:00:00")
        return (derive_value(held) or {}).get("date") == asked_date["date"]
    asked = parse_amount(wanted)
    if asked is None or cell.get("value_type") in ("boolean", "date", "error"):
        return False
    try:
        number = read_number(ctx.table, column, row, cell, sheet_units=ctx.sheet_units(row))
    except Refusal:
        return False
    amount, currency, percent = asked
    return (
        number.value == amount and percent == (number.unit.percent and percent)
        and currency in (None, number.unit.currency)
    )


def _ordered(ctx: _Context, column: dict, row: dict, cell: dict, item: Filter) -> bool:
    asked_date = derive_value(item.value)
    if asked_date and asked_date["type"] == "date":
        held = cell_text(cell).removesuffix("T00:00:00")
        found = derive_value(held)
        if not found or found["type"] != "date":
            raise Refusal(
                "malformed_values",
                f"{column['name']} in {describe_row(row)} is not a date that can be read one way: {held!r}",
                row_ids=[row["id"]],
            )
        left, right = found["date"], asked_date["date"]
    else:
        asked = parse_amount(item.value)
        if asked is None:
            raise Refusal("invalid_plan", f"{item.value!r} cannot be compared by size")
        number = read_number(ctx.table, column, row, cell, sheet_units=ctx.sheet_units(row))
        amount, currency, percent = asked
        if currency not in (None, number.unit.currency) or (percent and not number.unit.percent):
            raise Refusal(
                "incompatible_units", f"{item.value!r} is not in the unit of {column['name']} ({number.unit})",
            )
        left, right = number.value, amount
    return {"gt": left > right, "gte": left >= right, "lt": left < right, "lte": left <= right}[item.op]


def _matching(ctx: _Context, filters: list[Filter], *, every_row_must_be_decided: bool, repeats_ok: bool = False) -> list[dict]:
    resolved = [(ctx.column(f.column), f) for f in filters]
    row_ids = {r["id"] for r in ctx.table["rows"]}
    for _, item in resolved:
        if item.row_ids is not None and not set(item.row_ids) <= row_ids:
            raise Refusal("unknown_row", "a selected row is not in this authorized table")
    found = []
    for row in ctx.table["rows"]:
        if any(f.row_ids is not None and row["id"] not in f.row_ids for _, f in resolved):
            continue
        keep = True
        for column, item in resolved:
            cell = _cell(row, column)
            if cell is not None and cell.get("merged_into_anchor"):
                raise Refusal(
                    "missing_values",
                    f"{column['name']} is a merged cell in {describe_row(row)}, so its value there is not stated",
                    row_ids=[row["id"]],
                )
            if is_missing(cell):
                if every_row_must_be_decided:
                    raise Refusal(
                        "missing_values",
                        f"{column['name']} is {missing_kind(cell).replace('_', ' ')} in {describe_row(row)}, so whether that row counts is unknown",
                        row_ids=[row["id"]], missing_kind=missing_kind(cell),
                    )
                keep = False
                break
            assert cell is not None
            if item.op in ("eq", "ne"):
                keep = _same_value(ctx, column, row, cell, item.value) == (item.op == "eq")
            elif item.op == "in":
                keep = any(_same_value(ctx, column, row, cell, v) for v in item.values)
            else:
                keep = _ordered(ctx, column, row, cell, item)
            if not keep:
                break
        if keep:
            found.append(row)
    for column, item in resolved:
        if item.op == "in":
            _require_every_label(ctx, column, found, item, repeats_ok=repeats_ok)
    return found


def _require_every_label(ctx: _Context, column: dict, rows: list[dict], item: Filter, *, repeats_ok: bool = False) -> None:
    """An ``in`` filter is complete or it refuses: each listed value must be the label of exactly one of the rows
    that pass every filter. A value that picks out no row (the sum would silently leave it out) or several rows (it is
    not clear which is meant) never yields a partial result. ``repeats_ok``: a grouped or cross-column aggregate takes every
    row that has one of the values (a month printed once per site is all of that month), so several rows are the point; a
    value that picks out none still refuses."""
    missing, doubled = [], []
    for wanted in item.values:
        hits = [r for r in rows if (c := _cell(r, column)) is not None and _same_value(ctx, column, r, c, wanted)]
        if not hits:
            missing.append(wanted)
        elif len(hits) > 1:
            doubled.append((wanted, hits))
    if missing:
        raise Refusal(
            "incomplete_data",
            f"no row has {column['name']} {', '.join(repr(m) for m in missing)} (of the {len(item.values)} requested), "
            "so the result would leave it out",
        )
    if doubled and not repeats_ok:
        wanted, hits = doubled[0]
        raise Refusal(
            "ambiguous_row", f"{len(hits)} rows have {column['name']} {wanted!r}, for example "
            + " and ".join(describe_row(r) for r in hits[:2]), row_ids=[r["id"] for r in hits[:20]],
        )


_CAPTION = re.compile(r"(Table\s+\d+(?:\.\d+)?\s*[.:].*)$", re.IGNORECASE)


def caption_lines(text: str) -> tuple[str, ...]:
    """The "Table N. title" lines of printed page text, last one first-class (the nearest to the table)."""
    found = [" ".join(m.group(1).split()) for line in text.replace("\r", "\n").split("\n") if (m := _CAPTION.search(line))]
    return tuple(found[-1:])


class TableEngine:
    def __init__(
        self, session_factory: sessionmaker, store: ContentAddressedStore, *, max_pages: int = 0,
        row_context: bool = False, overlap_tolerance: float = 0.0, unit_provenance: bool = False, unit_suffixes: bool = False,
        temporal_normalization: bool = False,
    ):
        self._unit_provenance = unit_provenance
        self._temporal_normalization = temporal_normalization
        self._unit_suffixes = unit_suffixes
        self._table_lines: dict[str, tuple[str, ...]] = {}
        self._session_factory = session_factory
        self._row_context = row_context
        self._overlap_tolerance = overlap_tolerance
        self._store = store
        self._max_pages = max_pages
        self._reader = StructureReader(session_factory, store)
        self._resolver = EvidenceResolver(session_factory)

    def records(self, allowed_version_ids: Iterable[str]) -> dict[str, dict]:
        """``version id -> record`` for the in-scope versions that have tables."""
        allowed = set(restrict_versions(allowed_version_ids))
        found = {}
        for version_id in sorted(allowed):
            record = self._reader.record(version_id, allowed)
            if record is not None and record["tables"]:
                found[version_id] = record
        return found

    def table_context(self, version_id: str, table: dict, allowed_version_ids: Iterable[str]) -> tuple[str, ...]:
        """Text lines stored with the table's own passages (its printed caption and the headings above it), for
        an authorized version only; empty when the version is out of scope or has none."""
        allowed = set(restrict_versions(allowed_version_ids))
        if version_id not in allowed:
            return ()
        wanted = {p for row in table["rows"] for p in row["passages"]}
        with self._session_factory() as session:
            chunks = load_chunks(session, version_id)
        lines: list[str] = []
        first = None
        for position, chunk in enumerate(chunks):
            if chunk.chunk_id in wanted:
                lines += [c for c in chunk.locator.get("context") or [] if isinstance(c, str)]
                first = position if first is None else min(first, position)
        # the printed title and headings sit in the short text passages just before the table's own passages
        above: list[str] = []
        before = chunks[max(0, (first or 0) - 4): first or 0]
        if before and _csv_row(before[-1]):  # a CSV heading line: each column name is a line of its own, as printed
            names = [n for c in before if _csv_row(c) for n in c.text.removeprefix("Columns: ").split("; ")]
            above, before = [" ".join(n.split()) for n in names[-4:]], []
        for chunk in reversed(before):
            text = " ".join(chunk.text.split())
            if text.startswith("|"):
                break
            if len(text) > 300:  # a long passage ends with the table's own title and unit line: only that tail is taken
                tail = text[-260:]
                above.insert(0, tail[tail.find(" ") + 1:].lstrip("# ").strip())
                break
            above.insert(0, text.lstrip("# ").strip())
        # the caption/lead-in lines printed in the table's own passage before its first row ("**Table 2: Turbine availability ...**"):
        # the stored context can carry only the NEIGHBOURING passage's tail (a table whose caption is the first line of its passage)
        own: list[str] = []
        for chunk in chunks:
            # a CSV row passage is data ("Rate: 4"), never a caption or a definition
            if chunk.chunk_id in wanted and not _csv_row(chunk):
                for raw in chunk.text.split("\n"):
                    if raw.lstrip().startswith("|"):
                        break
                    line = " ".join(raw.replace("**", " ").lstrip("# ").split())
                    if line and len(line) <= 300 and not line.startswith("Sheet:"):
                        own.append(line)
                break
        merged = [x for x in dict.fromkeys([*own, *above, *lines]) if not x.lstrip().startswith("|")]
        return tuple(merged)[:12]

    def execute(
        self, plan: Plan | dict | str, allowed_version_ids: Iterable[str], *,
        records: dict[str, dict] | None = None, figures: bool = False, as_of: str | None = None, question: str = "",
    ) -> OperationResult:
        """Run ``plan`` within ``allowed_version_ids``; raises `Refusal`.
        ``records`` may pass what `records` returned for the same scope. ``as_of`` ("revised" or "original", from
        `adjust.select_as_of`) says which reading of a figure an update in the document's prose may change (INT-04)."""
        if isinstance(plan, (str, dict)):
            plan = parse_plan(plan)
        allowed = set(restrict_versions(allowed_version_ids))
        records = self.records(allowed) if records is None else records
        found = [
            (version_id, record, table)
            for version_id, record in records.items() if version_id in allowed
            for table in record["tables"] if table["id"] == plan.table
        ]
        if len(found) != 1:
            raise Refusal("unknown_table", "the table is not among the documents that may be searched")
        version_id, record, table = found[0]
        fresh = self._reader.record(version_id, allowed)
        if fresh is None:
            raise Refusal("unauthorized", "the selected document version is no longer available")
        if not any(t["id"] == plan.table for t in fresh["tables"]):
            raise Refusal("unknown_table", "the selected table is no longer available")
        # PDF tables are checked against their pages; DOCX tables are read from the file's own cell structure, which has no
        # layout to verify, so they use the same row and passage checks as a workbook. Other document kinds are not supported.
        if record["kind"] == "document" and not record["identity"]["file_name"].lower().endswith((".pdf", ".docx")):
            raise Refusal("unsupported", "calculations over tables in this file type are not supported")
        with self._session_factory() as session:
            chunks = {c.chunk_id: c for c in load_chunks(session, version_id)}
        ctx = _Context(version_id, record, table, chunks, figures=figures,
                       temporal_normalization=self._temporal_normalization)
        problem = integrity.structure_problem(record, table)
        ctx.problem = problem
        ctx.as_of = as_of
        ctx.allowed = tuple(sorted(allowed))
        ctx.question = question
        try:
            stated = adjust.extract_adjustments(record, table, version_id=version_id)
        except Exception:  # noqa: BLE001 -- reading the prose around a table never stops a calculation
            stated = []
        if stated:
            rows_q = unit_columns(table, table["rows"])
            ctx.overlay = adjust.RevisionOverlay(
                table, stated, lambda r, c: ctx.raw_number(c, r, rows_q),
                lambda r, c: bool(integrity.summary_reason(r, [c])))
        if table["header_basis"] == "none" or (problem or "").startswith("most columns"):
            raise Refusal("unverified_data", f"the table cannot be read reliably: {problem}")
        try:
            with localcontext() as exact:
                exact.prec = 60
                return self._dispatch(ctx, plan, problem)
        finally:
            if ctx.pages is not None:
                ctx.pages.close()

    def _dispatch(self, ctx: _Context, plan: Plan, problem: str | None) -> OperationResult:
        if isinstance(plan, Lookup):
            return self._lookup(ctx, plan)
        if isinstance(plan, Pairwise):
            return self._pairwise(ctx, plan)
        if isinstance(plan, RowAggregate):
            return self._row_aggregate(ctx, plan)
        named = None
        if any(f.op == "in" for f in plan_filters_of(plan)):
            # rows named one by one (each label must match exactly one row, or the operation refuses): what the result rests on
            # is those rows, so they are the ones whose reading is checked row by row; the table-level checks stay in force
            named = _matching(ctx, list(plan.filters), every_row_must_be_decided=True, repeats_ok=isinstance(plan, (GroupBy, ColumnsSum)))
        self._require_whole_table(ctx, problem, only=named)
        if isinstance(plan, Select):
            return self._select(ctx, plan)
        if isinstance(plan, Count):
            return self._count(ctx, plan)
        if isinstance(plan, GroupBy):
            return self._group(ctx, plan)
        if isinstance(plan, ColumnsSum):
            return self._columns_sum(ctx, plan)
        if isinstance(plan, ExtremumLookup):
            return self._extremum_lookup(ctx, plan)
        assert isinstance(plan, Aggregate)
        return self._aggregate(ctx, plan)

    # -- verification ---------------------------------------------------------

    def recovered_caption(self, version_id: str, table: dict, allowed_version_ids: Iterable[str]) -> tuple[str, ...]:
        """The printed caption ("Table 2. ...") found in the PDF text layer above the table's first row, for a table
        whose stored context holds none. Only an authorized PDF version is read; nothing is invented: when the page
        does not print a caption line above the table, the result is empty."""
        allowed = set(restrict_versions(allowed_version_ids))
        if version_id not in allowed:
            return ()
        record = self._reader.record(version_id, allowed)
        if record is None or not record["identity"]["file_name"].lower().endswith(".pdf"):
            return ()
        first = next((r for r in table["rows"] if (r.get("locator") or {}).get("page")), None)
        cell = next((c for c in (first or {}).get("cells", []) if (c.get("locator") or {}).get("bbox")), None)
        if first is None or cell is None:
            return ()
        ctx = _Context(version_id, record, table, {})
        try:
            pages = self._page_text(ctx)
            if pages is None:
                return ()
            page = first["locator"]["page"]
            width, height = pages.size(page)
            box = cell["locator"]["bbox"]
            top_of_row = box["t"] if box.get("origin") != "TOPLEFT" else height - box["t"]
            region = {"l": 0.0, "r": width, "b": top_of_row, "t": height, "origin": "BOTTOMLEFT"}
            text = pages.within(page, region)
        except Exception:  # noqa: BLE001 -- an unreadable page simply yields no caption
            return ()
        finally:
            if ctx.pages is not None:
                ctx.pages.close()
        return caption_lines(text)

    def _page_text(self, ctx: _Context) -> integrity.PageText | None:
        if ctx.pages is None:
            with self._session_factory() as session:
                version = session.get(EvidenceVersion, ctx.version_id)
                data = read_original_bytes(
                    self._store, content_hash=version.content_hash, file_path=version.file_path,
                    byte_size=version.byte_size, source_mtime=version.source_mtime,
                )
            if data is not None:
                ctx.pages = integrity.PageText(data)
        return ctx.pages

    def _require_whole_table(self, ctx: _Context, problem: str | None, only: list[dict] | None = None) -> None:
        if problem:
            raise Refusal("incomplete_data", f"the table may not be complete: {problem}")
        rows = ctx.table["rows"] if only is None else only
        if len(rows) > MAX_OPERATION_ROWS:
            raise Refusal("too_large", f"the table has more than {MAX_OPERATION_ROWS:,} rows")
        unlinked = [r["id"] for r in rows if r["coverage"] < 0.999 or not r["passages"] and any(
            not is_missing(c) for c in r["cells"])]
        if unlinked:
            raise Refusal(
                "incomplete_data", f"{len(unlinked)} rows cannot be traced to a citable passage", row_ids=unlinked[:20]
            )
        if not ctx.is_pdf:
            return
        if len(rows) > MAX_CHECKED_PDF_ROWS:
            raise Refusal("too_large", f"the PDF table has more than {MAX_CHECKED_PDF_ROWS:,} rows to check")
        for row in rows:
            reasons = integrity.inferred_reasons(ctx.table, row)
            if not reasons:
                bad = integrity.damaged_reason(ctx.table, row) or integrity.misplaced(ctx.table, row, self._overlap_tolerance)
                if bad:
                    reasons.append(f"it was read badly ({bad})")
            if reasons:
                raise Refusal(
                    "unverified_data", f"{describe_row(row)} is not verified: {reasons[0]}", row_ids=[row["id"]]
                )
        pages = self._page_text(ctx)
        if pages is None:
            raise Refusal("unverified_data", "the original PDF is not available to check the table against")
        if self._max_pages and pages.page_count > self._max_pages:
            raise Refusal("incomplete_data", "only the first pages of this PDF were read")
        risk = integrity.continuation_risk(pages, ctx.record, ctx.table)
        if risk:
            raise Refusal("incomplete_data", f"the table may not be complete: {risk}")
        for row in rows:
            wrong = integrity.page_disagrees(pages, row)
            if wrong:
                raise Refusal(
                    "unverified_data", f"{describe_row(row)} does not match the page: {wrong}", row_ids=[row["id"]]
                )
        leftover = integrity.region_leftover(pages, ctx.table)
        if leftover:
            raise Refusal("incomplete_data", f"the table may not be complete: {leftover}")

    def _single_row(
        self, ctx: _Context, filters: list[Filter], columns: list[dict] | None = None,
    ) -> tuple[dict, str, list[str]]:
        """The one row the filters pick out, with how far it can be trusted. ``columns`` are the columns
        to be read from it: where a table's headings change part way down, a row whose label is printed in
        two heading blocks is the one in the block the column belongs to."""
        rows = _matching(ctx, filters, every_row_must_be_decided=False)
        if len(rows) > 1 and columns and any("block_origin" in c for c in ctx.table["columns"]):
            blocks = {c.get("header_block", 0) for c in columns}
            if len(blocks) == 1:
                rows = [r for r in rows if r.get("header_block", 0) in blocks]
        said = " and ".join(f"{f.column} {f.op} {f.shown!r}" for f in filters)
        if not rows:
            # "no such row" is a claim about the whole table: the caller may state it only when every row was read and checked
            try:
                self._require_whole_table(ctx, ctx.problem)
                complete = True
            except Refusal:
                complete = False
            raise Refusal("no_matching_row", f"no row has {said}", table_complete=complete)
        if len(rows) > 1:
            raise Refusal(
                "ambiguous_row", f"{len(rows)} rows have {said}, for example "
                + " and ".join(describe_row(r) for r in rows[:2]), row_ids=[r["id"] for r in rows[:20]],
            )
        return self._trusted(ctx, rows[0])

    def _trusted(self, ctx: _Context, row: dict) -> tuple[dict, str, list[str]]:
        """How far one chosen row can be trusted (traceable passages; for a PDF, read soundly and agreeing with its page)."""
        if row["coverage"] < 0.999 or not row["passages"]:
            raise Refusal("incomplete_data", f"{describe_row(row)} cannot be traced to a citable passage")
        if not ctx.is_pdf:
            return row, VERIFIED, []
        # A row Docket rebuilt has no positions to hold to; it is labelled below.
        damaged = integrity.damaged_reason(ctx.table, row) or (
            None if integrity.inferred_reasons(ctx.table, row) else integrity.misplaced(ctx.table, row, self._overlap_tolerance)
        )
        if damaged:
            raise Refusal(
                "unverified_data", f"{describe_row(row)} was read badly ({damaged})", row_ids=[row["id"]]
            )
        reasons = integrity.inferred_reasons(ctx.table, row)
        if reasons:
            return row, INFERRED, [f"{describe_row(row)}: {r}" for r in reasons]
        pages = self._page_text(ctx)
        wrong = "the original PDF is not available" if pages is None else integrity.page_disagrees(pages, row)
        if wrong:
            return row, UNCHECKED, [f"{describe_row(row)} could not be checked: {wrong}"]
        return row, VERIFIED, []

    # -- evidence -------------------------------------------------------------

    @staticmethod
    def _chunks_for(ctx: _Context, row: dict, columns: list[dict]) -> list[str]:
        if ctx.record["kind"] != "csv":
            return list(row["passages"])
        wanted = {c["index"] + 1 for c in columns}
        return [p for p in row["passages"] if wanted.intersection(csv_columns(ctx.chunks[p].locator))]

    def _heading_chunks(self, ctx: _Context, columns: list[dict], row_chunks: list[str]) -> list[str]:
        headings = ctx.table.get("header_passages") or []
        if ctx.record["kind"] == "csv":
            wanted = {c["index"] + 1 for c in columns}
            return [p for p in headings if wanted.intersection(csv_columns(ctx.chunks[p].locator))]
        shown = fold(" ".join(ctx.chunks[p].text for p in row_chunks))
        if all(fold(c["header_path"][-1]) in shown for c in columns if c["header_path"]):
            return []
        return list(headings)

    def _result(
        self, ctx: _Context, plan: Plan, *, rows: list[dict], columns: list[dict],
        operands: list[Operand], verification: str = VERIFIED, notes: list[str] | None = None,
        value: str | None = None, unit: Unit | None = None, relation: str | None = None,
        rounded: str | None = None, groups: list[dict] | None = None, execution: dict | None = None,
    ) -> OperationResult:
        notes = list(notes or [])
        if any("formula" in c for r in rows for c in r["cells"] if c["column_id"] in {k["id"] for k in columns}):
            notes.append("includes formula results as last saved in the workbook")
        # every operand's own (first) passage before any supporting passage, so a capped list never drops a value's source
        row_chunks = list(dict.fromkeys([*(o.chunk_ids[0] for o in operands if o.chunk_ids), *(p for o in operands for p in o.chunk_ids)]))
        if not row_chunks:  # a count of rows: cite the rows themselves
            row_chunks = list(dict.fromkeys(p for r in rows for p in self._chunks_for(ctx, r, columns)))
        headings = self._heading_chunks(ctx, columns, row_chunks[:MAX_CITED_PASSAGES])
        cited = list(dict.fromkeys([*row_chunks[:MAX_CITED_PASSAGES], *headings]))
        identity = ctx.record["identity"]
        if (self._unit_provenance or declared_statements(ctx.table)) and operands and plan.operation != "count":  # a count is not in the unit of what was counted
            infos = [o.unit_info for o in operands if o.unit_info]
            if any(i["status"] == "conflict" for i in infos):
                notes.append("the source states conflicting units for these values: " + "; ".join(sorted({c for i in infos for c in i["conflicts"]})))
                unit = None
            elif infos and all(i["status"] == "stated" for i in infos) and len({i["unit"] for i in infos}) == 1:
                if unit is None or str(unit) == "no stated unit":
                    unit = infos[0]["unit"]
                first = infos[0]["sources"][0]
                notes.append(f"unit {display_unit(infos[0]['unit'])} stated in the source as {first['text']!r} ({first['scope']}: {first['origin']})".replace(" ()", ""))
        identity_unit = unit
        unapplied = plan.operation != "count" and _unit_left_out(ctx.table, columns, operands, unit)
        if unapplied:
            notes.append(f"the source states a unit ({unapplied}) that could not be applied to this figure; check the cited table")
        revision, partial = self._revision_record(ctx, operands, notes)
        partial = partial or bool(unapplied)
        return OperationResult(
            plan=plan, operation=plan.operation,
            table={
                "table_id": ctx.table["id"], "document": identity["file_name"], "sheet": ctx.table.get("sheet"),
                "evidence_version_id": ctx.version_id, "content_hash": identity["content_hash"],
            },
            value=value, unit=None if identity_unit is None else str(identity_unit), relation=relation, rounded=rounded,
            row_ids=[r["id"] for r in rows], operands=operands, verification=verification, notes=notes,
            row_labels=_labels(ctx.table, rows, self._row_context),
            evidence=self._resolver.resolve_many(cited),
            evidence_complete=len(row_chunks) <= MAX_CITED_PASSAGES, groups=list(groups or []),
            answer_status="partial" if partial else "complete", revision=revision, execution=execution,
            authorized=ctx.allowed,
        )

    def _revision_record(self, ctx: _Context, operands: list[Operand], notes: list[str]) -> tuple[dict | None, bool]:
        """INT-04: notes for the updates this result used or left out, and whether the result is only partial."""
        if ctx.overlay is None:
            return None, False
        used = [o for o in operands if o.adjustment]
        partial = False
        for o in used:
            for step in o.adjustment["steps"]:
                said = f"{step['recency'] + ': ' if step['recency'] else ''}{step['sentence']}"
                if o.adjustment["applied"]:
                    notes.append(f"revised using {said!r}: {o.adjustment['original_number']} -> {o.adjustment['revised_number']} ({step['transformation']})")
                    break
                notes.append(
                    f"the document also states a later update, {said!r}, that would change this figure "
                    f"({o.adjustment['original_number']} -> {o.adjustment['revised_number']}); it was not applied and the original figure is shown"
                    + ("" if ctx.as_of == "original" else "; ask for the revised or updated figure to apply it"))
                break
            if not o.adjustment["applied"] and ctx.as_of != "original":
                partial = True
        for adj, why in ctx.overlay.refused:
            notes.append(f"the update {adj.evidence.sentence!r} was not applied: {why}")
            partial = partial or ctx.as_of != "original"
        notes[:] = list(dict.fromkeys(notes))
        record = {
            "as_of": ctx.as_of or "unspecified",
            "adjustments": [a.model_dump() for a in [*ctx.overlay.adjustments, *ctx.overlay.unapplied]],
            "used": [{"row_id": o.row_id, "column_id": o.column_id, **o.adjustment} for o in used],
        }
        return record, partial

    def _unit_of(self, ctx: _Context, row: dict, column: dict) -> UnitInfo:
        lines = self._table_lines.get(ctx.table["id"])
        if lines is None:
            # A table whose context was scoped from the document's own blocks (INT-03) reads the declarations attached to
            # it, which stop at the previous table and the section heading; the loose text-above heuristic does not.
            lines = self._table_lines[ctx.table["id"]] = (
                () if ctx.table.get("context_scope") == "structure"
                else self.table_context(ctx.version_id, ctx.table, {ctx.version_id})
            )
        return _unit_info_for(
            ctx.table, column, row, _cell(row, column), row_lines=ctx.sheet_units(row), table_lines=lines,
            qualifiers=unit_columns(ctx.table, ctx.table["rows"]), suffix_units=self._unit_suffixes,
        )

    def _operand(
        self, ctx: _Context, role: str, row: dict, column: dict, number: Number | None = None,
        also: list[dict] | None = None,
    ) -> Operand:
        """``also``: columns whose passages support this operand (the filters)."""
        cell = _cell(row, column)
        unit = None if number is None else str(number.unit)
        info = None
        if self._unit_provenance or declared_statements(ctx.table):
            found = self._unit_of(ctx, row, column)
            info = found.to_record()
            if found.status == "stated" and unit in (None, "no stated unit"):
                unit = str(found.unit)
            elif found.status == "conflict":
                unit = None
        stated = ctx.logged.get((row["id"], column["id"])) or ctx.pending.get((row["id"], column["id"]))
        chunks = list(self._chunks_for(ctx, row, [column, *(also or [])]))
        if ctx.record["kind"] == "csv":  # the measured cell's own passage first: it is the one a capped citation list keeps
            chunks.sort(key=lambda p: column["index"] + 1 not in csv_columns(ctx.chunks[p].locator))
        if stated:  # the passages of the sentences that update this cell are cited with it
            chunks += [p for s in stated["steps"] for p in s["passages"] if p not in chunks and p in ctx.chunks]
        return Operand(
            role=role, row_id=row["id"], column_id=column["id"], column=column["name"],
            original=None if cell is None or is_missing(cell) and not cell_text(cell) else cell_text(cell),
            number=None if number is None else format(number.value, "f"),
            unit=unit, unit_info=info,
            locator={**row["locator"], **(cell or {}).get("locator", {})},
            chunk_ids=tuple(chunks), adjustment=stated,
        )

    # -- operations -------------------------------------------------------------

    def _lookup(self, ctx: _Context, plan: Lookup) -> OperationResult:
        columns = [ctx.column(name) for name in plan.columns]
        keys = [ctx.column(f.column) for f in plan.filters]
        row, verification, notes = self._single_row(ctx, plan.filters, columns)
        qualifiers = unit_columns(ctx.table, ctx.table["rows"]) if ctx.figures or ctx.overlay else []
        operands = [
            self._operand(ctx, "value", row, c, ctx.number(c, row, qualifiers) if ctx.figures or (
                ctx.overlay and ctx.overlay.touches(row, c)) else None, also=keys)
            for c in columns
        ]
        return self._result(
            ctx, plan, rows=[row], columns=[*keys, *columns], operands=operands,
            verification=verification, notes=notes,
        )

    def _pairwise(self, ctx: _Context, plan: Pairwise) -> OperationResult:
        sides, rows, columns, operands, notes, levels = [], [], [], [], [], []
        qualifiers = unit_columns(ctx.table, ctx.table["rows"])
        for role, side in (("left", plan.left), ("right", plan.right)):
            column = ctx.column(side.column)
            keys = [ctx.column(f.column) for f in side.filters]
            row, verification, side_notes = self._single_row(ctx, side.filters, [column])
            if integrity.summary_reason(row, [column]):
                notes.append(f"{describe_row(row)} looks like a total line")
            date_only = False
            try:
                number = ctx.number(column, row, qualifiers)
            except Refusal as refusal:
                # "how many days after A is B": two cells that print calendar dates are related as a count of days
                day = read_date(_cell(row, column)) if plan.operation == "difference" and refusal.code == "malformed_values" else None
                if day is None:
                    raise
                number, date_only = Number(Decimal(day.toordinal()), Unit(measure="days")), True
            sides.append(number)
            rows.append(row)
            columns += [*keys, column, *qualifiers]
            operands.append(self._operand(ctx, role, row, column, None if date_only else number, also=[*keys, *qualifiers]))
            notes += side_notes
            levels.append(verification)
        def reference() -> executor.Computed:
            unit = common_unit(sides)
            left, right = sides[0].value, sides[1].value
            relation = None
            if plan.operation == "compare":
                relation = "greater" if left > right else "less" if left < right else "equal"
            return executor.Computed(value=format(left - right, "f"), relation=relation, unit=unit)

        def bound():
            read = [ctx.column(side.column) for side in (plan.left, plan.right)]
            cells = [_bound(ctx, row, column, number) for row, column, number in zip(rows, read, sides)]
            return _request(ctx, cells, read, 2, same_entity=rows[0]["id"] == rows[1]["id"],
                            same_measure=read[0]["id"] == read[1]["id"])

        computed, execution = executor.run(plan.operation, reference, bound, precision=60)
        verification = INFERRED if INFERRED in levels else UNCHECKED if UNCHECKED in levels else VERIFIED
        return self._result(
            ctx, plan, rows=rows, columns=_unique(columns), operands=operands, verification=verification,
            notes=list(dict.fromkeys(notes)), value=computed.value, unit=computed.unit, relation=computed.relation,
            execution=execution,
        )

    def _row_aggregate(self, ctx: _Context, plan: RowAggregate) -> OperationResult:
        """sum / average / min / max ACROSS the listed columns of the one row the filters pick out. Every listed column must
        hold a number (an empty or non-numeric cell refuses the operation, it is never read as zero), the columns must share
        a unit (`common_unit` refuses a mixture, and an unknown unit is not treated as a stated one), and a minimum or
        maximum is reported with EVERY column that holds it."""
        columns = [ctx.column(name) for name in plan.columns]
        keys = [ctx.column(f.column) for f in plan.filters]
        row, verification, notes = self._single_row(ctx, plan.filters, columns)
        missing = [c for c in columns if is_missing(_cell(row, c))]
        if missing:
            raise Refusal(
                "missing_values", f"{', '.join(c['name'] for c in missing)} has no value in {describe_row(row)}; "
                f"{missing_kind(_cell(row, missing[0])).replace('_', ' ')} is not zero", row_ids=[row["id"]],
            )
        qualifiers = unit_columns(ctx.table, ctx.table["rows"])
        numbers = [ctx.number(c, row, qualifiers) for c in columns]
        base = plan.operation.removeprefix("row_")
        cells = lambda: _request(  # noqa: E731
            ctx, [_bound(ctx, row, c, n) for c, n in zip(columns, numbers)], columns, len(columns), same_entity=True)
        computed, execution = executor.run(base, lambda: _aggregated(base, [f"{row['id']}/{c['id']}" for c in columns], numbers),
                                           cells, precision=60)
        unit, rounded, result = computed.unit, computed.rounded, Decimal(computed.value)
        if base in ("min", "max"):
            holders = [c["name"] for c, n in zip(columns, numbers) if n.value == result]
            notes = [*notes, f"the {'lowest' if base == 'min' else 'highest'} value, {format(result, 'f')}, is in "
                     + (f"{len(holders)} columns tied: " if len(holders) > 1 else "column ") + ", ".join(holders)]
        order = [c for c, n in zip(columns, numbers) if base in ("sum", "average") or n.value == result]
        order += [c for c in columns if c not in order]
        by_col = {c["id"]: n for c, n in zip(columns, numbers)}
        operands = [self._operand(ctx, "value", row, c, by_col[c["id"]], also=[*keys, *qualifiers]) for c in order]
        return self._result(
            ctx, plan, rows=[row], columns=_unique([*keys, *columns, *qualifiers]), operands=operands, verification=verification,
            notes=list(dict.fromkeys(notes)), value=computed.value, unit=unit, rounded=rounded, execution=execution,
        )

    def _select(self, ctx: _Context, plan: Select) -> OperationResult:
        columns = [ctx.column(name) for name in plan.columns]
        keys = [ctx.column(f.column) for f in plan.filters]
        rows = _matching(ctx, plan.filters, every_row_must_be_decided=True)
        if not rows:
            raise Refusal("no_matching_row", "no row matches the filters")
        if len(rows) > MAX_LISTED_ROWS:
            raise Refusal("too_large", f"{len(rows):,} rows match; at most {MAX_LISTED_ROWS} are listed")
        operands = [self._operand(ctx, "listed", r, c, also=keys) for r in rows for c in columns]
        return self._result(
            ctx, plan, rows=rows, columns=_unique([*keys, *columns]), operands=operands, value=str(len(rows)),
        )

    def _selected(self, ctx: _Context, filters: list[Filter], column: dict | None, *, repeats_ok: bool = False) -> list[dict]:
        rows = (
            _matching(ctx, filters, every_row_must_be_decided=True, repeats_ok=repeats_ok) if filters else list(ctx.table["rows"])
        )
        if not rows:
            raise Refusal("no_matching_row", "no row matches the filters")
        hidden = [r["id"] for r in rows if r["locator"].get("hidden")]
        if hidden:
            raise Refusal(
                "incomplete_data", f"{len(hidden)} of the matching rows are hidden in the sheet, and whether they "
                "count is not clear", row_ids=hidden[:20],
            )
        for row in rows:
            reason = integrity.summary_reason(row, [column] if column else [])
            if reason:
                raise Refusal(
                    "summary_rows", f"{describe_row(row)} looks like a total line ({reason}); including it "
                    "would count values twice", row_ids=[row["id"]],
                )
        return rows

    def _count(self, ctx: _Context, plan: Count) -> OperationResult:
        keys = [ctx.column(f.column) for f in plan.filters]
        column = ctx.column(plan.column) if plan.column else None
        rows = self._selected(ctx, plan.filters, column)
        notes, counted = [], rows
        if column is not None:
            merged = [r for r in rows if (_cell(r, column) or {}).get("merged_into_anchor")]
            if merged:
                raise Refusal(
                    "missing_values", f"{column['name']} is a merged cell in {describe_row(merged[0])}",
                    row_ids=[r["id"] for r in merged[:20]],
                )
            counted = [r for r in rows if not is_missing(_cell(r, column))]
            if len(counted) < len(rows):
                notes.append(
                    f"{len(rows) - len(counted)} of {len(rows)} matching rows have no value in "
                    f"{column['name']} and are not counted"
                )
        shown = column or (keys[0] if keys else ctx.table["columns"][0])
        operands = [self._operand(ctx, "value", r, shown, also=keys) for r in counted]
        computed, execution = executor.run(
            "count", lambda: executor.Computed(value=str(len(counted))),
            lambda: _request(ctx, [_bound(ctx, r, shown, None) for r in counted], [shown], len(counted)),
        )
        return self._result(
            ctx, plan, rows=rows, columns=_unique([*keys, shown]), operands=operands, notes=notes,
            value=computed.value, execution=execution,
        )

    def _aggregate(self, ctx: _Context, plan: Aggregate) -> OperationResult:
        column = ctx.column(plan.column)
        keys = [ctx.column(f.column) for f in plan.filters]
        rows = self._selected(ctx, plan.filters, column)
        missing = [r for r in rows if is_missing(_cell(r, column))]
        if missing:
            raise Refusal(
                "missing_values",
                f"{column['name']} has no value in {len(missing)} of {len(rows)} matching rows (first: "
                f"{describe_row(missing[0])}); {missing_kind(_cell(missing[0], column)).replace('_', ' ')} is not zero",
                row_ids=[r["id"] for r in missing[:20]],
                missing_kinds=sorted({missing_kind(_cell(r, column)) for r in missing}),
            )
        qualifiers = unit_columns(ctx.table, ctx.table["rows"])
        numbers = [ctx.number(column, r, qualifiers) for r in rows]

        def bound():
            labelled = [f for f in plan.filters if f.op == "in"]
            cells = [_bound(ctx, r, column, n, filters=labelled, total_line=bool(integrity.summary_reason(r, [column])))
                     for r, n in zip(rows, numbers)]
            return _request(ctx, cells, [column], len(rows), labelled, same_measure=True)

        computed, execution = executor.run(plan.operation, lambda: _aggregated(plan.operation, [f"{r['id']}/{column['id']}" for r in rows], numbers),
                                           bound, precision=60)
        unit, rounded, result = computed.unit, computed.rounded, Decimal(computed.value)
        used = rows
        if plan.operation in ("min", "max"):
            used = [r for r, n in zip(rows, numbers) if n.value == result]
        by_row = {r["id"]: n for r, n in zip(rows, numbers)}
        also = [*keys, *qualifiers]
        if plan.operation in ("min", "max"):
            also = [*also, ctx.table["columns"][0]]  # what names the row
        # The rows holding a minimum or maximum come first, so they are cited.
        order = used + [r for r in rows if r not in used]
        operands = [self._operand(ctx, "value", r, column, by_row[r["id"]], also=also) for r in order]
        return self._result(
            ctx, plan, rows=rows, columns=_unique([*also, column]), operands=operands,
            value=computed.value, unit=unit, rounded=rounded, execution=execution,
        )

    def _group(self, ctx: _Context, plan: GroupBy) -> OperationResult:
        """An aggregate per group. Every selected row must name its group and (but for a count) hold a number; the numbers
        must share one unit. ``pick`` keeps the group with the largest or smallest aggregate and names every tied group."""
        group_col = ctx.column(plan.group_by)
        column = ctx.column(plan.column) if plan.column else None
        keys = [ctx.column(f.column) for f in plan.filters]
        rows = self._selected(ctx, plan.filters, column or group_col, repeats_ok=True)
        unnamed = [r for r in rows if is_missing(_cell(r, group_col)) or not cell_text(_cell(r, group_col)).strip()]
        if unnamed:
            raise Refusal("missing_values", f"{group_col['name']} names no group in {describe_row(unnamed[0])}",
                          row_ids=[r["id"] for r in unnamed[:20]])
        numbers: dict[str, Number] = {}
        if column is not None and plan.aggregate != "count":
            missing = [r for r in rows if is_missing(_cell(r, column))]
            if missing:
                raise Refusal("missing_values", f"{column['name']} has no value in {len(missing)} of {len(rows)} matching rows "
                              f"(first: {describe_row(missing[0])}); it is not zero", row_ids=[r["id"] for r in missing[:20]])
            qualifiers = unit_columns(ctx.table, ctx.table["rows"])
            numbers = {r["id"]: ctx.number(column, r, qualifiers) for r in rows}
        shown_column = column or group_col
        ident = {r["id"]: f"{r['id']}/{shown_column['id']}" for r in rows}
        by_group: dict[str, list[dict]] = {}
        names: dict[str, str] = {}
        key_of: dict[str, str] = {}
        for r in rows:
            label = " ".join(cell_text(_cell(r, group_col)).split())
            key_of[r["id"]] = fold(label)
            by_group.setdefault(fold(label), []).append(r)
            names.setdefault(fold(label), label)

        def reference() -> executor.Computed:
            unit = common_unit(list(numbers.values())) if numbers else Unit()
            if numbers and plan.aggregate == "sum" and unit.percent:
                raise Refusal("incompatible_units", "percentages are not added together")
            scored = []
            for key, members in by_group.items():
                values = [numbers[m["id"]].value for m in members] if numbers else [Decimal(1)] * len(members)
                result, rounded = _reduce(plan.aggregate, values)
                scored.append({"group": names[key], "value": format(result, "f"), "rounded": rounded,
                               "members": [ident[m["id"]] for m in members], "_number": result})
            value = rounded = None
            if plan.pick != "all":
                best = (max if plan.pick == "max" else min)(g["_number"] for g in scored)
                scored = [g for g in scored if g["_number"] == best]
                value, rounded = format(best, "f"), scored[0]["rounded"]
            return executor.Computed(
                value=value, rounded=rounded, unit=unit,
                winners=[m for g in scored for m in g["members"]] if plan.pick != "all" else [],
                groups=[{k: v for k, v in g.items() if k != "_number"} for g in scored])

        def bound():
            labelled = [f for f in plan.filters if f.op == "in"]
            cells = [_bound(ctx, r, shown_column, numbers.get(r["id"]), filters=labelled, group=names[key_of[r["id"]]],
                            total_line=bool(integrity.summary_reason(r, [shown_column]))) for r in rows]
            return _request(ctx, cells, [shown_column], len(rows), labelled, same_measure=True)

        computed, execution = executor.run("group", reference, bound, aggregate=plan.aggregate, pick=plan.pick, precision=60)
        unit = computed.unit if numbers else None
        row_of = {v: k for k, v in ident.items()}
        shown = [{"group": g["group"], "value": g["value"], "rounded": g["rounded"], "rows": [row_of[m] for m in g["members"]]}
                 for g in computed.groups]
        value, rounded = computed.value, computed.rounded
        notes: list[str] = []
        if plan.pick != "all":
            if len(shown) > 1:
                notes.append(f"{len(shown)} groups are tied at {value}: " + ", ".join(g["group"] for g in shown))
            notes.append(f"{'highest' if plan.pick == 'max' else 'lowest'} of {len(by_group)} groups")
        first = {r["id"] for g in shown for r in rows if r["id"] in g["rows"]}
        order = [r for r in rows if r["id"] in first] + [r for r in rows if r["id"] not in first]
        also = [*keys, group_col]
        operands = [self._operand(ctx, "value", r, column or group_col, numbers.get(r["id"]), also=also) for r in order]
        return self._result(ctx, plan, rows=rows, columns=_unique([*also, *([column] if column else [])]), operands=operands,
                            notes=notes, value=value, unit=unit, rounded=rounded, groups=shown, execution=execution)

    def _extremum_lookup(self, ctx: _Context, plan: ExtremumLookup) -> OperationResult:
        """Argmax or argmin, then a lookup: the one row with the largest or smallest (signed, exact) value of ``by``, and its
        ``columns``. Section headings and printed total or subtotal lines do not compete. A row without a number in ``by``
        makes the extreme unknowable, so it refuses; a tie for the extreme is an ambiguity, never a pick; values in
        different units are not compared."""
        by = ctx.column(plan.by)
        columns = [ctx.column(name) for name in plan.columns]
        if any(is_label_column(c) for c in columns):  # the row's own label is not a measure of it
            raise Refusal("plan_mismatch", "an extremum lookup returns measures of the row, not its label column")
        keys = [ctx.column(f.column) for f in plan.filters]
        rows = _matching(ctx, list(plan.filters), every_row_must_be_decided=True) if plan.filters else list(ctx.table["rows"])
        totals = aggregate_rows(ctx.table)
        notes: list[str] = []
        pool, skipped = [], []
        for r in rows:
            if r.get("role") in ("section", "subheading") or _heading_only(r):
                continue
            if r["id"] in totals or integrity.summary_reason(r, [by]):
                skipped.append(r)
                continue
            pool.append(r)
        if skipped:
            notes.append(f"{len(skipped)} total or subtotal line(s) were not compared: " + "; ".join(describe_row(r) for r in skipped[:3]))
        if len(pool) < 2:
            raise Refusal("no_matching_row", "fewer than two rows compete for the extreme")
        hidden = [r["id"] for r in pool if r["locator"].get("hidden")]
        if hidden:
            raise Refusal("incomplete_data", f"{len(hidden)} of the rows are hidden in the sheet, and whether they compete is not clear",
                          row_ids=hidden[:20])
        missing = [r for r in pool if is_missing(_cell(r, by))]
        if missing:
            raise Refusal("missing_values", f"{by['name']} has no value in {len(missing)} of {len(pool)} rows (first: "
                          f"{describe_row(missing[0])}); the {'highest' if plan.pick == 'max' else 'lowest'} cannot be known",
                          row_ids=[r["id"] for r in missing[:20]])
        qualifiers = unit_columns(ctx.table, ctx.table["rows"])
        numbers = {r["id"]: ctx.number(by, r, qualifiers) for r in pool}
        ident = {r["id"]: f"{r['id']}/{by['id']}" for r in pool}

        def reference() -> executor.Computed:
            unit = common_unit(list(numbers.values()))  # refuses values in different units
            best = (max if plan.pick == "max" else min)(n.value for n in numbers.values())
            winners = [r for r in pool if numbers[r["id"]].value == best]
            if len(winners) > 1:
                raise Refusal("ambiguous_row", f"{len(winners)} rows tie for the {'highest' if plan.pick == 'max' else 'lowest'} "
                              f"{by['name']} ({format(best, 'f')}), for example " + " and ".join(describe_row(r) for r in winners[:2]),
                              row_ids=[r["id"] for r in winners[:20]])
            return executor.Computed(value=format(best, "f"), unit=unit, winners=[ident[winners[0]["id"]]])

        try:
            computed, execution = executor.run(
                f"arg{plan.pick}", reference,
                lambda: _request(ctx, [_bound(ctx, r, by, numbers[r["id"]]) for r in pool], [by], len(pool), same_measure=True),
                precision=60)
        except Refusal as refusal:
            tied = [r for r in pool if r["id"] in refusal.details.get("row_ids", [])]
            if refusal.code != "ambiguous_row" or not tied:
                raise
            # the same words whoever found the tie: they name the rows, which only this side can do
            raise Refusal("ambiguous_row", f"{len(tied)} rows tie for the {'highest' if plan.pick == 'max' else 'lowest'} "
                          f"{by['name']} ({format(numbers[tied[0]['id']].value, 'f')}), for example "
                          + " and ".join(describe_row(r) for r in tied[:2]), row_ids=[r["id"] for r in tied]) from None
        unit, best = computed.unit, Decimal(computed.value)
        winner = next(r for r in pool if ident[r["id"]] == computed.winners[0])
        row, verification, more = self._trusted(ctx, winner)
        label_col = ctx.table["columns"][0]
        also = [*keys, label_col]
        figures = {c["id"]: ctx.number(c, row, qualifiers) if ctx.figures else None for c in columns}
        operands = [self._operand(ctx, "ranked", row, by, numbers[row["id"]], also=also)]
        operands += [self._operand(ctx, "value", row, c, figures[c["id"]], also=[*also, by]) for c in columns]
        notes.append(f"{'highest' if plan.pick == 'max' else 'lowest'} {by['name']} of {len(pool)} rows: {format(best, 'f')}")
        return self._result(ctx, plan, rows=[row], columns=_unique([*also, by, *columns]), operands=operands,
                            verification=verification, notes=notes + more, value=computed.value, unit=unit, execution=execution)

    def _columns_sum(self, ctx: _Context, plan: ColumnsSum) -> OperationResult:
        """The sum of every value of the listed columns over the selected rows; the columns must share one unit."""
        columns = [ctx.column(name) for name in plan.columns]
        keys = [ctx.column(f.column) for f in plan.filters]
        rows = self._selected(ctx, plan.filters, columns[0], repeats_ok=True)
        for column in columns:
            missing = [r for r in rows if is_missing(_cell(r, column))]
            if missing:
                raise Refusal("missing_values", f"{column['name']} has no value in {len(missing)} of {len(rows)} selected rows "
                              f"(first: {describe_row(missing[0])}); it is not zero", row_ids=[r["id"] for r in missing[:20]])
        qualifiers = unit_columns(ctx.table, ctx.table["rows"])
        cells = [(r, c, ctx.number(c, r, qualifiers)) for r in rows for c in columns]

        def bound():
            labelled = [f for f in plan.filters if f.op == "in"]
            bound_cells = [_bound(ctx, r, c, n, filters=labelled, total_line=bool(integrity.summary_reason(r, [c])))
                           for r, c, n in cells]
            return _request(ctx, bound_cells, columns, len(rows) * len(columns), labelled)

        computed, execution = executor.run(
            "sum", lambda: _aggregated("sum", [f"{r['id']}/{c['id']}" for r, c, _ in cells], [n for _, _, n in cells]),
            bound, precision=60)
        unit = computed.unit
        operands = [self._operand(ctx, "value", r, c, n, also=[*keys, *qualifiers]) for r, c, n in cells]
        return self._result(ctx, plan, rows=rows, columns=_unique([*keys, *columns, *qualifiers]), operands=operands,
                            value=computed.value, unit=unit, execution=execution)


def _heading_only(row: dict) -> bool:
    """A region or group heading line: a label and no value in any other column (a row with some figures is never one)."""
    filled = [c for c in row["cells"] if not is_missing(c) and cell_text(c).strip()]
    return len(filled) <= 1 and len(row["cells"]) > 1


def _reduce(operation: str, values: list[Decimal]) -> tuple[Decimal, str | None]:
    """One aggregate of exact Decimal values, and the rounded display when an average does not terminate."""
    rounded = None
    if operation == "sum":
        result = sum(values, Decimal(0))
    elif operation == "average":
        result = sum(values, Decimal(0)) / len(values)
        places = max(2, *(-min(v.as_tuple().exponent, 0) for v in values))
        short = result.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP)
        if short != result:
            rounded = format(short, "f")
    elif operation == "count":
        result = Decimal(len(values))
    else:
        result = min(values) if operation == "min" else max(values)
    return result, rounded


def _aggregated(operation: str, ids: list[str], numbers: list[Number]) -> executor.Computed:
    """The Python reference for sum, average, min and max over bound numbers."""
    unit = common_unit(numbers)
    if operation == "sum" and unit.percent:
        raise Refusal("incompatible_units", "percentages are not added together")
    result, rounded = _reduce(operation, [n.value for n in numbers])
    winners = [i for i, n in zip(ids, numbers) if n.value == result] if operation in ("min", "max") else []
    return executor.Computed(value=format(result, "f"), rounded=rounded, unit=unit, winners=winners)


def _bound(
    ctx: _Context, row: dict, column: dict, number: Number | None, *, filters: list[Filter] | None = None, **extra,
) -> dict:
    """One cell as an operand of the Rust core: whose it is, what it measures, when, where it was read, and the members of an
    ``in`` filter it stands for."""
    members = [
        fold(wanted) for item in filters or [] for wanted in item.values
        if (cell := _cell(row, ctx.column(item.column))) is not None and _same_value(ctx, ctx.column(item.column), row, cell, wanted)
    ]
    return executor.operand(
        f"{row['id']}/{column['id']}", None if number is None else number.value, None if number is None else number.unit,
        version_id=ctx.version_id, **({"members": members} if members else {}),
        **semantics.facts(ctx.table, row, column),
        evidence=semantics.evidence(ctx.version_id, ctx.table, row, column, TableEngine._chunks_for(ctx, row, [column])),
        **extra,
    )


def _request(
    ctx: _Context, cells: list[dict], columns: list[dict], expected: int, filters: list[Filter] | None = None, **same,
) -> tuple[list[dict], dict]:
    """The operands with what must hold of them. The requirements come from the plan and the question, not from the operands."""
    return cells, {
        "authorized_versions": list(ctx.allowed), "expected_operands": expected, "same_version": True,
        "required_members": [fold(v) for item in filters or [] for v in item.values],
        **semantics.requirements(ctx.question, ctx.table, columns, cells), **{k: v for k, v in same.items() if v},
    }


def _description_column(table: dict) -> dict | None:
    """The column that says in words what each row is (a place, a name, a title), when the table has
    exactly such a column besides the first: its values are mostly words (they contain a space), none is a
    number, and nearly every one is different. ``None`` when no column qualifies or the
    choice is not clear (two columns are equally good)."""
    best: list[tuple[float, dict]] = []
    for column in table["columns"][1:]:
        values = [cell_text(_cell(r, column)).strip() for r in table["rows"]]
        values = [v for v in values if v]
        if len(values) < 2 or len(values) < 0.8 * len(table["rows"]):
            continue
        spoken = sum(" " in v for v in values)  # words, not codes or timestamps
        if any(parse_amount(v) is not None for v in values) or spoken < 0.6 * len(values):
            continue
        if len(set(values)) < 0.9 * len(values):
            continue
        best.append((len(set(values)) / len(values), column))
    best.sort(key=lambda item: -item[0])
    if not best or (len(best) > 1 and best[0][0] == best[1][0]):
        return None
    return best[0][1]


def _labels(table: dict, rows: list[dict], row_context: bool = False) -> dict[str, str]:
    first = table["columns"][0]
    described = _description_column(table) if row_context else None
    out = {}
    for row in rows:
        text = cell_text(_cell(row, first)).strip()
        label = f"{first['name']} {text}" if text else describe_row(row)
        if described is not None:
            more = cell_text(_cell(row, described)).strip()
            if more:
                label += f"; {described['name']} {more}"
        out[row["id"]] = label
    return out


def _unique(columns: list[dict]) -> list[dict]:
    return list({c["id"]: c for c in columns}.values())
