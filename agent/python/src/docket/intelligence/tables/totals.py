"""A printed total among the rows an aggregate runs over.

A table that prints its own total ("Total", "Full year 2024", "Year total") beside the lines it totals would be counted twice by a
sum, and an average, a maximum or a count over "every row" would include a figure that is not one of the things asked about. The
engine refuses such a plan (`summary_rows`, `check_result`), which is safe but turns "the average monthly figure" into a refusal.

Here the printed total is found two ways, and only these:

* by its label (``Total``, ``Subtotal``, ``Grand total``, ``Full year``, ``Year total``, ``Annual total``, ``All ...``);
* by arithmetic: in every figure column the plan reads, its value equals the sum of the other rows (within the rounding of the
  printed figures) and there are at least three other rows. A row that really is the sum of the others cannot be one of them.

`exclude` returns the plan with a ``ne`` filter per such row (the row's own printed label, which must be unique in the table) and
the description of what was set aside, so the answer can say it. Nothing is excluded unless the plan reads every row (no filter
of its own) or the filters leave the total in. The refusal stays when a label is not unique or the rows left still hold a subtotal.
"""

from __future__ import annotations

import re
from decimal import Decimal

from docket.intelligence.tables.plan import Aggregate, ColumnsSum, Count, Filter, plan_columns
from docket.intelligence.tables.units import cell_text, fold, is_label_column, parse_amount

_TOTAL_LABEL = re.compile(
    r"(?:grand\s+|sub[\s-]*)?totals?(?:\b.*)?|(?:full|whole)[\s-]+year\b.*|year[\s-]+total|annual\s+total|all\b.*|overall|combined|sum", re.I)
MIN_OTHERS = 3


def _label(row: dict, table: dict) -> str:
    column = next((c for c in table["columns"] if is_label_column(c)), None)
    if column is None:
        return ""
    cell = next((c for c in row["cells"] if c["column_id"] == column["id"]), None)
    return cell_text(cell).strip() if cell is not None else ""


def _amount(row: dict, column_id: str) -> Decimal | None:
    cell = next((c for c in row["cells"] if c["column_id"] == column_id), None)
    parsed = parse_amount(cell_text(cell)) if cell is not None and cell_text(cell).strip() else None
    return parsed[0] if parsed else None


def _decimals(row: dict, column_id: str) -> int:
    cell = next((c for c in row["cells"] if c["column_id"] == column_id), None)
    text = cell_text(cell).strip() if cell is not None else ""
    return len(text.rsplit(".", 1)[1].rstrip("%")) if re.search(r"\.\d+%?$", text) else 0


def is_sum_of_others(table: dict, row: dict, column_ids: list[str]) -> bool:
    """Whether ``row`` equals the sum of every other figure row in each of the columns (and holds a figure in every one)."""
    if not column_ids:
        return False
    for column_id in column_ids:
        mine = _amount(row, column_id)
        others = [(r, _amount(r, column_id)) for r in table["rows"] if r is not row and r.get("role") not in ("section", "subheading")]
        figures = [v for _, v in others if v is not None]
        if mine is None or len(figures) < MIN_OTHERS or sum(abs(v) for v in figures) == 0:
            return False
        places = max((_decimals(r, column_id) for r, _ in others), default=0)
        # Whole-number columns must add up exactly: a slack of half a unit per row would call 7 the "total" of 5, 3 and 0.
        tolerance = Decimal(len(figures)) * Decimal(10) ** -places / 2 + Decimal("1e-9") if places else Decimal(0)
        if abs(sum(figures) - mine) > tolerance:
            return False
    return True


def printed_totals(table: dict, columns: list[str]) -> list[tuple[dict, str]]:
    """``(row, why)`` for each row that is a printed total of the others, for the figure columns named."""
    names = {fold(c) for c in columns}
    ids = [c["id"] for c in table["columns"] if fold(c["name"]) in names and not is_label_column(c)]
    found = []
    for row in table["rows"]:
        label = _label(row, table)
        if not label:
            continue
        if _TOTAL_LABEL.fullmatch(label):
            found.append((row, f"its label {label!r} says it is a total"))
        elif is_sum_of_others(table, row, ids):
            found.append((row, f"in every column read it equals the sum of the other rows ({label!r})"))
    return found


def exclude(plan, table: dict) -> tuple[object, list[dict]]:
    """The plan without the printed totals it would otherwise read, and what was set aside (empty when nothing changed)."""
    if not isinstance(plan, (Aggregate, ColumnsSum, Count)) or plan.filters:
        return plan, []
    columns = plan_columns(plan)
    totals = printed_totals(table, columns)
    if not totals or len(totals) >= len(table["rows"]) - 1:
        return plan, []
    label_column = next((c for c in table["columns"] if is_label_column(c)), None)
    if label_column is None:
        return plan, []
    labels = [_label(r, table) for r in table["rows"]]
    if any(labels.count(_label(r, table)) != 1 for r, _ in totals):
        return plan, []  # the printed label does not single the row out
    if any(re.match(r"(?i)sub[\s-]*total", _label(r, table)) is not None for r in table["rows"] if r not in [t for t, _ in totals]):
        return plan, []
    filters = [Filter(column=label_column["name"], op="ne", value=_label(r, table)) for r, _ in totals]
    if len(filters) > 6:
        return plan, []
    return plan.model_copy(update={"filters": filters}), [
        {"action": "printed_total_excluded", "row": _label(r, table), "reason": why} for r, why in totals]


_CLOSER_LABEL = re.compile(r"(?:sub[\s-]*)?totals?\b.*", re.I)


def part_of_printed_total(table: dict, part_row_id: str, whole_row_id: str, column_id: str) -> str | None:
    """Whether the table ITSELF shows that one row is a part of another's printed total, in a column: the whole row's figure equals
    the sum of the table's leaf rows (or of its subtotal rows) and the part is one of those summands. A description of the proof, or
    None. This is arithmetic over printed cells, not a guess from labels, so a share of the whole may be computed from it."""
    if part_row_id == whole_row_id:
        return None
    rows = {r["id"]: r for r in table["rows"]}
    if part_row_id not in rows or whole_row_id not in rows:
        return None
    whole = _amount(rows[whole_row_id], column_id)
    if whole is None or whole <= 0:
        return None
    others = [(r, _amount(r, column_id)) for r in table["rows"] if r["id"] != whole_row_id]
    figured = [(r, v) for r, v in others if v is not None and r.get("role") not in ("section", "subheading")]
    closers = [(r, v) for r, v in figured if _CLOSER_LABEL.fullmatch(_label(r, table))]
    leaves = [(r, v) for r, v in figured if (r, v) not in closers]
    places = max((_decimals(r, column_id) for r, _ in figured), default=0)
    for name, group in (("leaf rows", leaves), ("subtotal rows", closers)):
        if len(group) >= 2 and any(r["id"] == part_row_id for r, _ in group):
            tolerance = Decimal(len(group)) * Decimal(10) ** -places / 2 + Decimal("1e-9")
            if abs(sum(v for _, v in group) - whole) <= tolerance:
                return f"{_label(rows[whole_row_id], table)!r} equals the sum of the table's {name}, and {_label(rows[part_row_id], table)!r} is one of them"
    return None
