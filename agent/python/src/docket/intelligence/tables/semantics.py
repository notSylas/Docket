"""What each operand of a calculation is a figure of (entity, measure, period) and where it was read, and what the plan and the
question require of them. The Rust core (`rust_execution` = shadow or rust) checks one against the other; Python mode builds none
of this. Deterministic; a property that cannot be read is left out, never guessed."""

from __future__ import annotations

import re

from docket.intelligence.tables import periods
from docket.intelligence.tables.entities import _IDENTITY, bind_entity, normalize
from docket.intelligence.tables.units import cell_text, fold


def _cell(row: dict, column_id: str) -> dict | None:
    return next((c for c in row["cells"] if c["column_id"] == column_id), None)


def entity_of(table: dict, row: dict) -> str | None:
    """The record a row is about: its identity column when the table has one, else its first column."""
    columns = [c for c in table["columns"] if normalize(c["name"]) in _IDENTITY] or table["columns"][:1]
    cell = _cell(row, columns[0]["id"]) if columns else None
    text = normalize(cell_text(cell)) if cell is not None else ""
    return text or None


def _key(year: int, ordinal: int, kind: str) -> str:
    return f"{year}-{ordinal:02d}" if kind == "month" else f"{year}-{kind}{ordinal}"


def period_of(table: dict, row: dict, column: dict) -> str | None:
    """The quarter or half the column is headed by, else the month the row's label prints."""
    found = periods.column_period_key(column["name"])
    if found is not None:
        kind = "Q" if re.search(r"(?i)q[1-4]", column["name"]) else "H"
        return _key(found[0], found[1] // (3 if kind == "Q" else 6), kind)
    for first in table["columns"][:1]:
        cell = _cell(row, first["id"])
        month = periods.resolve_period(cell_text(cell)) if cell is not None else None
        if month is not None and month[0] and month[1]:
            return _key(month[0], month[1], "month")
    return None


def facts(table: dict, row: dict, column: dict) -> dict:
    found = {"entity": entity_of(table, row), "measure": fold(column["name"]), "period": period_of(table, row, column)}
    return {k: v for k, v in found.items() if v}


def evidence(version_id: str, table: dict, row: dict, column: dict, chunk_ids: list[str]) -> list[dict]:
    page = row["locator"].get("page")
    return [{"id": chunk_id, "version_id": version_id, "table_id": table["id"], "row_id": row["id"], "column_id": column["id"],
             **({"page": page} if isinstance(page, int) else {})} for chunk_id in dict.fromkeys(chunk_ids)]


def part_evidence(part) -> list[dict]:
    """The passages behind one part of a combination, each once."""
    version = part.table.get("evidence_version_id") or ""
    return [{"id": chunk_id, "version_id": version}
            for chunk_id in dict.fromkeys(c for operand in part.operands for c in operand.chunk_ids)]


def asked_periods(question: str) -> list[str]:
    """The periods the question names one by one, each with its own year. A range ("January to March"), or any month or quarter
    named without a year, gives nothing: which periods are meant is then not certain enough to require them."""
    asked = question.casefold()
    if periods.range_stated(question) or periods._ranges(asked):  # noqa: SLF001
        return []
    month = periods._MONTH  # noqa: SLF001
    months = re.findall(rf"(?<![a-z])({month})\.?,?\s+((?:19|20)\d{{2}})(?!\d)", asked)
    if re.findall(rf"(?<![a-z])(?!may(?![a-z])(?!\s+(?:19|20)))(?:{month})(?![a-z])(?!\.?,?\s+(?:19|20)\d{{2}})", asked):
        return []
    parts = re.findall(r"(?<![a-z0-9])([qh])([1-4])\s*[-/ ]?\s*((?:19|20)\d{2})(?!\d)", asked)
    if len(re.findall(r"(?<![a-z0-9])[qh][1-4](?![0-9])", asked)) != len(parts) or re.search(r"\b(?:quarters?|half)\b", asked):
        return []
    found = [_key(int(y), periods._NUMBER[m], "month") for m, y in months]  # noqa: SLF001
    found += [_key(int(y), int(n), kind.upper()) for kind, n, y in parts]
    return list(dict.fromkeys(found))


def _kind(period: str) -> str:
    return period[5] if period[5] in "QH" else "month"


def requirements(question: str, table: dict, columns: list[dict], cells: list[dict]) -> dict:
    """``required_measures``: the columns the plan reads. ``required_entities``: the one entity the question names. Periods: those
    the question names, only when every operand has a period of the same kind (a quarter cannot be matched to month rows)."""
    out: dict = {"required_measures": list(dict.fromkeys(fold(c["name"]) for c in columns))}
    row_id = bind_entity(question, table) if question else None
    if row_id is not None:
        named = entity_of(table, next(r for r in table["rows"] if r["id"] == row_id))
        if named:
            out["required_entities"] = [named]
    asked = asked_periods(question)
    held = [c.get("period") for c in cells]
    if asked and all(held) and {_kind(p) for p in held} == {_kind(p) for p in asked}:
        out["required_periods"] = asked
    return out
