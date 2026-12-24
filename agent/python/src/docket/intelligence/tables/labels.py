"""Row labels the planner wrote against the labels the table stores (flag `table_recovery`, applied after validation).

The validator has already established that the value is grounded in the question. What can still be wrong is the mapping from the
question's words to the table's own label for the row:

* a SECTION HEADER row ("Northern Europe") is a heading with no figures of its own; the figures sit on the row that closes the
  section ("Subtotal - Northern Europe", "Total Northern Europe"). A plan that reads a figure from the header reads an empty cell.
  When the header has no value in any column the plan reads and exactly one closing row of that section exists, the plan is
  pointed at the closing row;
* a PARTIAL label ("Stroke ward" for the stored "Ward 7 Stroke"): when the stored column has no row of that exact label, the
  value's content words are all in exactly one stored label, and at least one of them is a distinctive word (four letters or
  more), that row is the one named.

Both rewrites are exact stored labels, recorded in the result (`normalized`), applied only to `eq` filters on the table's row-name
column, and never when they would make the choice ambiguous. They are refused (the plan stays as it was) otherwise.
"""

from __future__ import annotations

import re

from docket.intelligence.tables.plan import Filter, Pairwise, plan_columns
from docket.intelligence.tables.units import cell_text, fold, is_label_column, strip_accounting_prefix

_STOP = frozenset("the a an of and or for to in on at by with all from as is per ward wards department unit".split())
_CLOSERS = ("subtotal", "sub total", "sub-total", "total")


def _words(text: str) -> list[str]:
    return [w for w in re.findall(r"[a-z0-9]+", fold(text)) if w]


def _stem(w: str) -> str:
    return w[:-1] if len(w) > 3 and w.endswith("s") and not w.endswith("ss") else w


def _label_column(table: dict) -> dict | None:
    return next((c for c in table["columns"] if is_label_column(c)), None)


def _rows_by_label(table: dict, column: dict) -> dict[str, list[dict]]:
    out: dict[str, list[dict]] = {}
    for row in table["rows"]:
        cell = next((c for c in row["cells"] if c["column_id"] == column["id"]), None)
        text = " ".join(cell_text(cell).split()) if cell is not None else ""
        if text:
            out.setdefault(fold(text), []).append(row)
    return out


def _has_figure(row: dict, column_ids: set[str]) -> bool:
    return any(c["column_id"] in column_ids and cell_text(c).strip() for c in row["cells"])


def _closing_row(label: str, by_label: dict[str, list[dict]]) -> tuple[str, dict] | None:
    wanted = fold(strip_accounting_prefix(label)).strip(" :")
    found = []
    for key, rows in by_label.items():
        stripped = fold(strip_accounting_prefix(key)).strip(" :")
        for closer in _CLOSERS:
            if re.fullmatch(rf"{re.escape(closer)}\s*[-\u2013:]?\s*{re.escape(wanted)}", stripped) and len(rows) == 1:
                found.append((key, rows[0]))
    return found[0] if len(found) == 1 else None


def _period_label(value: str, table: dict, by_label: dict, record: dict | None) -> tuple[str, dict] | None:
    """"August 2024" for the stored row "August" of a table whose period rows carry no year: when the year the value names is exactly
    the one year the table's file or caption establishes (`periods.period_years`), the stored month label is the row meant."""
    from docket.intelligence.tables import periods

    if record is None:
        return None
    resolved = periods.resolve_period(value)
    if not resolved or not resolved[0] or not resolved[1]:
        return None
    year, month = resolved
    if periods.period_years(record, table, [value]) != {str(year)}:
        return None
    hits = [k for k in by_label if periods.is_month(k) and periods._NUMBER.get(k.strip().rstrip(".")) == month]
    if len(hits) != 1 or len(by_label[hits[0]]) != 1:
        return None
    return hits[0], {"action": "period_value_to_stored_month", "from": value, "to": hits[0],
                     "reason": f"the table's own caption or file name establishes {year} for its month rows"}


def _resolve(value: str, table: dict, column: dict, read_ids: set[str], by_label: dict, record: dict | None = None) -> tuple[str, dict] | None:
    key = fold(value)
    if key not in by_label:
        period = _period_label(value, table, by_label, record)
        if period is not None:
            shown = next(cell_text(c) for c in by_label[period[0]][0]["cells"] if c["column_id"] == column["id"])
            return " ".join(shown.split()), {**period[1], "to": " ".join(shown.split())}
    if key in by_label:
        rows = by_label[key]
        if len(rows) == 1 and not _has_figure(rows[0], read_ids):
            closing = _closing_row(value, by_label)
            if closing is not None and _has_figure(closing[1], read_ids):
                shown = next(cell_text(c) for c in closing[1]["cells"] if c["column_id"] == column["id"])
                return " ".join(shown.split()), {
                    "action": "section_header_to_closing_row", "from": value, "to": " ".join(shown.split()),
                    "reason": "the named row is a section heading with no figures of its own; the section's figures are on its closing row"}
        return None
    mine = [_stem(w) for w in _words(value) if w not in _STOP]
    if not any(len(w) >= 4 for w in mine):
        return None
    hits = [k for k in by_label if all(w in {_stem(x) for x in _words(k)} for w in mine)]
    if len(hits) != 1 or len(by_label[hits[0]]) != 1:
        return None
    shown = next(cell_text(c) for c in by_label[hits[0]][0]["cells"] if c["column_id"] == column["id"])
    return " ".join(shown.split()), {
        "action": "partial_label_to_unique_row", "from": value, "to": " ".join(shown.split()),
        "reason": "the stored label contains every distinctive word of the name and no other row does"}


def resolve(plan, table: dict, record: dict | None = None):
    """``(plan, records)``: the plan with row-name filter values mapped to the stored labels they stand for (see the module doc)."""
    column = _label_column(table)
    if column is None:
        return plan, []
    by_label = _rows_by_label(table, column)
    names = {fold(column["name"])}
    read = {fold(c) for c in plan_columns(plan)}
    read_ids = {c["id"] for c in table["columns"] if fold(c["name"]) in read and not is_label_column(c)}
    records: list[dict] = []

    def fix(filters: list[Filter]) -> list[Filter]:
        out = []
        for f in filters:
            if f.op == "eq" and f.value is not None and fold(f.column) in names:
                resolved = _resolve(f.value, table, column, read_ids, by_label, record)
                if resolved is not None:
                    out.append(f.model_copy(update={"value": resolved[0]}))
                    records.append(resolved[1])
                    continue
            out.append(f)
        return out

    if isinstance(plan, Pairwise):
        left = plan.left.model_copy(update={"filters": fix(plan.left.filters)})
        right = plan.right.model_copy(update={"filters": fix(plan.right.filters)})
        return (plan.model_copy(update={"left": left, "right": right}) if records else plan), records
    filters = getattr(plan, "filters", None)
    if not filters:
        return plan, []
    new = fix(list(filters))
    return (plan.model_copy(update={"filters": new}) if records else plan), records
