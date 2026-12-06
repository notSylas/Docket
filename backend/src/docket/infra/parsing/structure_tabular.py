"""Structured evidence for spreadsheets and CSV files (see `structure`).

Built from what the existing parsers already read: no second reading of the file
and no change to how it is chunked.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import Decimal

from openpyxl.utils import get_column_letter, range_boundaries

from docket.core.config import settings
from docket.infra.parsing.text_family import ParsedText, csv_rows
from docket.infra.parsing.values import derive_value
from docket.infra.parsing.xlsx_wrapper import CellData, ParsedWorkbook, SheetData


def _typed(cell: CellData) -> tuple[object, str]:
    """The stored value in a JSON form, with its type."""
    value = cell.value
    if cell.is_error:
        return (cell.error_text, "error")
    if value is None:
        return (None, "empty")
    if isinstance(value, bool):
        return (value, "boolean")
    if isinstance(value, (int, float)):
        return (value, "number")
    if isinstance(value, (datetime, date, time)):
        return (value.isoformat(), "date")
    return (str(value), "text")


def _cell(cell: CellData) -> dict:
    value, value_type = _typed(cell)
    record: dict = {
        "column": cell.column - 1, "value": value, "value_type": value_type,
        "locator": {"cell": cell.coordinate},
    }
    if cell.is_formula:
        record["formula"] = cell.formula_text
    if cell.number_format and cell.number_format != "General":
        record["number_format"] = cell.number_format
    if cell.scaling_hint:
        record["display_scale"] = cell.scaling_hint
    if cell.merged_range:
        record["merged_range"] = cell.merged_range
    if cell.merged_non_anchor:
        record["merged_into_anchor"] = True
    derived = None
    if value_type == "number":
        amount = Decimal(repr(value))
        derived = {"type": "number", "number": str(amount)}
        if cell.is_percentage:
            percent = format((amount * 100).normalize(), "f")  # "20", never "2E+1"
            derived = {"type": "number", "number": percent, "percent": True}
    elif value_type == "text":
        derived = derive_value(value)
    if derived:
        record["derived"] = derived
    return record


_MAX_BAND_ROWS = 3  # a header band taller than this is not read as headings
_MAX_SKIPPED = 3  # section or caption lines allowed between the heading band and the first data row
_NUMBER_CHECK_ROWS = 8


def _blank(cell: CellData) -> bool:
    return cell.value is None or (isinstance(cell.value, str) and not cell.value.strip())


def _filled(row) -> list[CellData]:
    """The cells of a row that hold a value (merge placeholders and empty strings do not)."""
    return [c for c in row.cells if not c.merged_non_anchor and not _blank(c)]


def _text_only(cells: list[CellData]) -> bool:
    return all(isinstance(c.value, str) and not c.is_formula and not c.is_error for c in cells)


def _has_number(cells: list[CellData]) -> bool:
    return any(isinstance(c.value, (int, float, date, datetime)) and not isinstance(c.value, bool) for c in cells)


def _year_row(cells: list[CellData]) -> bool:
    """A row of whole-number calendar years only (2020, 2021, ...): headings of the columns, never data."""
    values = [c.value for c in cells]
    return (
        len(cells) >= 2 and len(set(values)) == len(values)
        and all(isinstance(v, int) and not isinstance(v, bool) and 1000 <= v <= 2999 for v in values)
        and all(not c.is_formula and not c.is_error for c in cells)
    )


_YEAR_SUFFIXED = re.compile(r"^\s*([12]\d{3})\s?[A-Za-z]\s*$")  # "2026F", "2025E", "2024P"


def _year_item(cell: CellData) -> int | None:
    value = cell.value
    if cell.is_formula or cell.is_error:
        return None
    if isinstance(value, int) and not isinstance(value, bool) and 1000 <= value <= 2999:
        return value
    match = _YEAR_SUFFIXED.match(value) if isinstance(value, str) else None
    return int(match.group(1)) if match else None


def _recovery() -> bool:
    return bool(getattr(settings, "heading_recovery", False))


def _year_band_row(cells: list[CellData]) -> bool:
    """Headings that are years in increasing order (some may carry a letter, "2026F") next to
    plain text headings ("Change 2024-25"): at least three years, everything else text."""
    if not _recovery():
        return False
    years = [_year_item(c) for c in cells]
    found = [y for y in years if y is not None]
    if len(found) < 3 or any(a >= b for a, b in zip(found, found[1:])):
        return False
    others = [c for c, y in zip(cells, years) if y is None]
    return _text_only(others) and not _year_row(cells)


def _metadata_row(cells: list[CellData]) -> bool:
    """A short line such as "United States | Data as of: | 2026-12-02": text plus dates, no numbers."""
    if not _recovery() or not 1 < len(cells) <= 3 or not any(isinstance(c.value, str) for c in cells):
        return False
    return all(
        (isinstance(c.value, str) or isinstance(c.value, (date, datetime))) and not c.is_formula and not c.is_error
        for c in cells
    )


def _index_row(cells: list[CellData]) -> bool:
    """A row of column numbers 1, 2, 3, ... (counting up by one, it may start over at 1 for each block of
    columns): it numbers the columns, it is not data."""
    values = [c.value for c in cells]
    return _recovery() and (
        len(cells) >= 5 and all(isinstance(v, int) and not isinstance(v, bool) for v in values)
        and values[0] == 1 and all(b - a == 1 or b == 1 for a, b in zip(values, values[1:])) and all(not c.is_formula for c in cells)
    )


def _heading_cells(cells: list[CellData]) -> bool:
    return _text_only(cells) or _year_row(cells) or _year_band_row(cells)


def _tidy(text: object) -> str:
    return " ".join(str(text).split())


def _header_band(sheet: SheetData) -> dict | None:
    """Headings read from the cells of a sheet whose first row is only a title.

    Report-style sheets put a title (and caption lines) above the real headings, and
    the headings can span two or three rows with merged group cells ("United States"
    over "Total", "1 unit", ...). Everything here comes from cells the sheet holds: a
    heading is the text above the column (a merged cell counts for every column it
    spans), nothing is guessed from the data below. Returns ``None`` (the sheet is
    read exactly as before) unless the reading is unambiguous: the first row is a
    single title, one all-text band of at most three rows sits directly above the
    first rows of numbers, every column with data under it has a heading, and no two
    columns end up with the same heading."""
    if len(set(sheet.headers.values())) != 1:
        return None  # the first row is already a row of headings (or there is none)
    rows = list(sheet.rows)
    def year_headings(i: int) -> bool:
        """A row of years directly under a row of text, with other kinds of numbers below it."""
        if i == 0 or i + 1 >= len(rows) or not _year_row(_filled(rows[i])):
            return False
        above, below = rows[i - 1], rows[i + 1]
        return (
            above.row == rows[i].row - 1 and len(_filled(above)) >= 2 and _text_only(_filled(above))
            and below.row == rows[i].row + 1 and not _year_row(_filled(below))
        )

    def year_band(i: int) -> bool:
        return 0 <= i < len(rows) and _year_band_row(_filled(rows[i]))

    def heading_line(i: int) -> bool:
        """Not data: a year-heading row under a text or metadata line, a metadata line right above one, a column-number row."""
        cells = _filled(rows[i])
        adjacent = lambda j: 0 <= j < len(rows) and abs(rows[j].row - rows[i].row) == 1  # noqa: E731
        if year_headings(i) or _index_row(cells):
            return True
        if year_band(i) and adjacent(i - 1) and (_metadata_row(_filled(rows[i - 1])) or _text_only(_filled(rows[i - 1]))):
            return True
        return _metadata_row(cells) and adjacent(i + 1) and (year_band(i + 1) or _year_row(_filled(rows[i + 1])))

    data_at = next(
        (i for i, r in enumerate(rows) if len(_filled(r)) >= 2 and _has_number(_filled(r)) and not heading_line(i)),
        None,
    )
    if data_at is None:
        return None
    # Walk up from the first row of numbers: skip section/caption lines (one text cell),
    # then take the run of consecutive all-text rows.
    def skippable(i: int) -> str | None:
        cells = _filled(rows[i])
        if len(cells) <= 1 and _text_only(cells):
            return "line"
        if _index_row(cells):
            return "index"
        if cells and _text_only(cells):
            above = rows[i - 1] if i > 0 else None
            if above is not None and len(cells) <= 3 and year_band(i - 1) and rows[i].row - above.row > 1:
                return "caption"  # a units line ("Billion Dollars") under the year headings
            if above is not None and above.row == rows[i].row - 1 and _index_row(_filled(above)):
                return "code"  # series codes under the column numbers
        return None

    i, skipped, cut, extra, indexed = data_at - 1, 0, 0, [], False
    while i >= 0 and (kind := skippable(i)):
        if kind != "line":
            cut = max(cut, i + 1)
            indexed = indexed or kind == "index"
            if kind in ("caption", "code"):
                extra.append(rows[i])
        i, skipped = i - 1, skipped + 1
    if i < 0 or skipped > _MAX_SKIPPED:
        return None
    run = [i]
    while run[0] - 1 >= 0 and rows[run[0] - 1].row == rows[run[0]].row - 1:
        above = _filled(rows[run[0] - 1])
        if not above or not _heading_cells(above):
            break
        run.insert(0, run[0] - 1)
    while run and len(_filled(rows[run[0]])) <= 1:
        run.pop(0)  # a title or caption line directly above the headings
    if not run or len(run) > _MAX_BAND_ROWS + (2 if indexed else 0) or any(not _heading_cells(_filled(rows[k])) for k in run):
        return None
    if len(_filled(rows[run[0]])) < 2:
        return None
    band_first = run[0]
    # Everything between the title row and the band must be text (captions), never numbers.
    preamble = rows[:band_first]
    if any(not (_text_only(_filled(r)) or _metadata_row(_filled(r))) for r in preamble):
        return None
    band_rows = {rows[k].row: rows[k] for k in run}
    spans = []
    for text in sheet.merged_ranges:
        low_col, low_row, high_col, high_row = range_boundaries(text)
        if low_row in band_rows:
            spans.append((low_col, high_col, low_row, high_row))
    width = max((c.column for r in rows for c in r.cells), default=0)
    paths: list[list[str]] = []
    provenance: list[dict] = []
    for column in range(1, width + 1):
        path, where, raws = [], [], []
        for number, row in band_rows.items():
            own = next((c for c in _filled(row) if c.column == column), None)
            if own is None:
                span = next((s for s in spans if s[0] <= column <= s[1] and s[2] <= number <= s[3]), None)
                own = None if span is None else next(
                    (c for c in _filled(band_rows[span[2]]) if c.column == span[0]), None)
            if own is None:
                continue
            label = _tidy(own.value)
            if not path or path[-1] != label:
                path.append(label)
                where.append(own.coordinate)
                raws.append(str(own.value))
        # extracted: one cell, as written; normalized: one cell, whitespace tidied; inferred: composed of several
        kind = "inferred" if len(path) > 1 else ("extracted" if raws == path else "normalized")
        paths.append(path)
        provenance.append({"basis": kind, "cells": where})
    named = [" / ".join(p) for p in paths if p]
    if len(set(named)) != len(named):
        return None  # two columns would share a heading
    after = rows[max(run[-1] + 1, cut) :][:_NUMBER_CHECK_ROWS]
    stub = _recovery() and not paths[0]  # the leftmost (row label or line number) column may stay unnamed: no heading is invented for it
    for row in after:
        cells = _filled(row)
        if len(cells) >= 2 and any(not paths[c.column - 1] for c in cells if c.column != 1 or paths[0] or not stub):
            return None  # data under a column that has no heading: not a safe reading
    return {
        "paths": paths, "provenance": provenance, "band_rows": [rows[k].row for k in run],
        "preamble": [
            {"row": r.row, "cells": {c.coordinate: _tidy(c.value) for c in _filled(r)}} for r in [*preamble, *sorted(extra, key=lambda r: r.row)]
        ],
        "first_data_index": max(run[-1] + 1, cut),
    }


def _table_rows(sheet: SheetData, band: dict | None) -> tuple[list, list[dict]]:
    """The rows of a sheet that belong to its table, and the footnote lines below them."""
    rows_in = list(sheet.rows)
    notes: list[dict] = []
    if band is not None:
        rows_in = rows_in[band["first_data_index"]:]
        while rows_in and len(_filled(rows_in[-1])) <= 1 and _text_only(_filled(rows_in[-1])):
            last = rows_in.pop()  # footnote and source lines below the data are not rows of it
            if _filled(last):
                notes.insert(0, {"row": last.row, "text": _tidy(_filled(last)[0].value)})
    return rows_in, notes


def _section_label(row, width: int) -> str | None:
    """The label of a section row: one text cell in the first column, merged across the whole width of the
    table, nothing else on the row ("Annual Totals", "Year 2025"). A label that is merely followed by empty
    cells is a row with missing values, not a section, so the merge is required."""
    filled = _filled(row)
    if len(filled) != 1 or filled[0].column != 1 or not isinstance(filled[0].value, str):
        return None
    cell = filled[0]
    if not cell.merged_range or cell.is_formula or cell.is_error:
        return None
    low_col, low_row, high_col, high_row = range_boundaries(cell.merged_range)
    if low_col != 1 or high_col < width or low_row != high_row:
        return None
    text = _tidy(cell.value)
    return None if not text or derive_value(text) is not None else text


@dataclass
class SheetLayout:
    """How a sheet reads as one table: its heading band, which rows are the table's, and the sections in it."""
    band: dict | None
    table_rows: set[int]
    sections: dict[int, str]  # row number of a section row -> its label
    parents: dict[int, str]  # row number of a row under a section -> the section's label (the whole path, " / "-joined)
    section_source: dict[int, int]  # row number of a row under a section -> the section row
    paths: dict[int, list[str]] = field(default_factory=dict)  # row number -> the section path above it
    evidence: dict[int, list[str]] = field(default_factory=dict)  # section row -> why it is one ("merged", "bold", ...)


def _numeric_cells(row) -> dict[int, float]:
    return {c.column: float(c.value) for c in row.cells
            if c.column > 1 and isinstance(c.value, (int, float)) and not isinstance(c.value, bool) and not c.is_error}


def _inferred_label(row) -> tuple[str, CellData] | None:
    """A label row that is NOT merged: one text cell in the first column and nothing else on the row. Whether it is a
    section is decided by `_section_evidence`; on its own it is a data row with missing values."""
    filled = _filled(row)
    if len(filled) != 1 or filled[0].column != 1 or not isinstance(filled[0].value, str):
        return None
    cell = filled[0]
    if cell.is_formula or cell.is_error:
        return None
    text = _tidy(cell.value)
    return None if not text or derive_value(text) is not None else (text, cell)


def _subtotal_row(rows: list, i: int) -> int | None:
    """Index of the first later row whose numbers equal, column by column, the sum of the numeric rows between the label
    row ``i`` and it (at least two rows, at least two columns): the block's own total line. Arithmetic in the file is
    structural evidence that the rows above belong together under the label."""
    sums: dict[int, float] = {}
    counted = 0
    for j in range(i + 1, len(rows)):
        numbers = _numeric_cells(rows[j])
        if counted >= 2 and len(numbers) >= 2 and all(
            c in sums and abs(sums[c] - v) <= max(1e-9, 1e-9 * abs(v)) for c, v in numbers.items()
        ) and any(abs(v) > 0 for v in numbers.values()):
            return j
        if numbers:
            counted += 1
            for c, v in numbers.items():
                sums[c] = sums.get(c, 0.0) + v
    return None


def _section_evidence(rows: list, position: int, cell: CellData) -> list[str]:
    """Layout evidence that an unmerged label row heads the rows below it; empty when there is none (then it is a row
    with missing values, as before): a bold label, rows below it indented deeper than it, or a later total line that
    equals the sum of the rows between."""
    found: list[str] = []
    following = rows[position + 1] if position + 1 < len(rows) else None
    if cell.bold:
        found.append("bold")
    first = next((c for c in following.cells if c.column == 1), None) if following is not None else None
    if first is not None and first.indent > cell.indent:
        found.append("indent")
    total = _subtotal_row(rows, position)
    if total is not None:
        found.append(f"subtotal_row:{rows[total].row}")
    return found


def sheet_layout(sheet: SheetData, *, evidence: bool | None = None) -> SheetLayout:
    """``evidence`` (default: ``settings.spreadsheet_section_evidence``) also reads unmerged label rows as sections when the
    layout supports it (see `_section_evidence`) and nests sections by indent; off, only merged section rows count."""
    if evidence is None:
        evidence = settings.spreadsheet_section_evidence
    band = _header_band(sheet)
    rows_in, _notes = _table_rows(sheet, band)
    width = max({c.column for row in rows_in for c in row.cells} | set(sheet.headers), default=0)
    sections: dict[int, str] = {}
    parents: dict[int, str] = {}
    source: dict[int, int] = {}
    paths: dict[int, list[str]] = {}
    why: dict[int, list[str]] = {}
    stack: list[tuple[int, str, int]] = []  # (indent, label, row)
    for position, row in enumerate(rows_in):
        label, reasons, indent = None, [], 0
        if row.row != sheet.header_row:
            label = _section_label(row, width)
            if label is not None:
                reasons = ["merged"]
            elif evidence:
                found = _inferred_label(row)
                if found is not None:
                    reasons = _section_evidence(rows_in, position, found[1])
                    label, indent = (found[0], found[1].indent) if reasons else (None, 0)
            if label is not None and reasons == ["merged"]:
                indent = next(iter(_filled(row))).indent
        following = rows_in[position + 1] if position + 1 < len(rows_in) else None
        nested = (evidence and following is not None and _inferred_label(following) is not None
                  and _inferred_label(following)[1].indent > indent)  # a deeper section label directly below
        if label is not None and following is not None and (len(_filled(following)) >= 2 or nested):
            while stack and stack[-1][0] >= indent:
                stack.pop()
            if stack:  # a nested section row carries the path above it
                paths[row.row] = [x[1] for x in stack]
                parents[row.row] = " / ".join(paths[row.row])
                source[row.row] = stack[-1][2]
            stack.append((indent, label, row.row))
            sections[row.row] = label
            why[row.row] = reasons
            continue
        if stack:
            paths[row.row] = [x[1] for x in stack]
            parents[row.row] = " / ".join(paths[row.row])
            source[row.row] = stack[-1][2]
    return SheetLayout(band, {r.row for r in rows_in}, sections, parents, source, paths, why)


def _sheet_table(sheet: SheetData) -> dict:
    layout = sheet_layout(sheet)
    band = layout.band
    rows_in, notes = _table_rows(sheet, band)
    used = set(sheet.headers) | {c.column for row in rows_in for c in row.cells}
    width = max(used, default=0)
    columns = []
    for column in range(1, width + 1):
        letter = get_column_letter(column)
        if band is not None:
            path = band["paths"][column - 1] if column <= len(band["paths"]) else []
            header = " / ".join(path)
            record = {
                "index": column - 1, "letter": letter, "name": header or f"Column {letter}",
                "header_path": list(path),
            }
            if path:
                record["header_provenance"] = band["provenance"][column - 1]
            columns.append(record)
            continue
        header = sheet.headers.get(column)
        columns.append({
            "index": column - 1, "letter": letter, "name": header or f"Column {letter}",
            "header_path": [header] if header else [],
        })
    rows = []
    for row in rows_in:
        cells = [_cell(c) for c in row.cells]
        letters = [get_column_letter(c.column) for c in row.cells]
        locator = {"sheet": sheet.name, "row": row.row, "range": f"{letters[0]}{row.row}:{letters[-1]}{row.row}"}
        if row.hidden:
            locator["hidden"] = True
        entry: dict = {"locator": locator, "cells": cells}
        if row.row in layout.sections:
            entry["role"] = "section"
            if layout.evidence.get(row.row) not in (None, ["merged"]):
                entry["section_evidence"] = layout.evidence[row.row]  # unmerged label read as a section: why
        if row.row in layout.parents:
            context = {
                "path": list(layout.paths.get(row.row) or [layout.parents[row.row]]), "basis": "section_label_row",
                "source_row": layout.section_source[row.row],
            }
            if layout.evidence.get(layout.section_source[row.row]) not in (None, ["merged"]):
                context["basis"] = "section_row_layout_evidence"
                context["evidence"] = layout.evidence[layout.section_source[row.row]]
            entry["context"] = context
        rows.append(entry)
    table = {
        "sheet": sheet.name, "columns": columns, "rows": rows,
        "header_basis": "first_non_empty_row", "header_row": sheet.header_row,
        "merged_ranges": sheet.merged_ranges, "hidden_columns": sheet.hidden_columns,
        "filtered": sheet.filtered,
    }
    if band is not None:
        table.update(
            header_basis="sheet_header_band", header_rows=band["band_rows"], title_rows=[sheet.header_row],
            preamble=band["preamble"], notes_below=notes,
        )
    return table


def extract_workbook(workbook: ParsedWorkbook) -> dict:
    """One table per sheet that has content."""
    tables = [_sheet_table(s) for s in workbook.sheets if s.header_row is not None]
    return {"blocks": [], "sections": [], "tables": tables}


def extract_csv(parsed: ParsedText) -> dict:
    """One table; every field of every record, empty ones included, exactly as
    the file has it. Record numbers count the header record, as the citations do."""
    if not parsed.blocks:
        return {"blocks": [], "sections": [], "tables": []}
    first = parsed.blocks[0].locator
    has_header = bool(first.get("has_header"))
    records, _dialect = csv_rows(parsed.decoded.text)
    head = int(first.get("header_record") or 1) if has_header else 0
    headers = records[head - 1] if has_header else []
    width = max((len(r) for r in records), default=0)
    columns = []
    for index in range(width):
        header = headers[index] if index < len(headers) else ""
        columns.append({
            "index": index, "name": header or f"Column {index + 1}",
            "header_path": [header] if header else [],
        })
    rows = []
    for number, record in enumerate(records, 1):
        if number <= head or not any(v.strip() for v in record):
            continue
        cells = []
        for index, value in enumerate(record):
            cell: dict = {
                "column": index, "value": value, "value_type": "text",
                "locator": {"record": number, "column": index + 1},
            }
            derived = derive_value(value)
            if derived:
                cell["derived"] = derived
            cells.append(cell)
        rows.append({"locator": {"record": number}, "cells": cells})
    table = {
        "columns": columns, "rows": rows, "header_basis": "first_record" if has_header else "none",
        "delimiter": first.get("delimiter"), "encoding": first.get("encoding"),
    }
    if head > 1:  # lines above the heading record are the file's title, kept as written
        table["header_record"] = head
        table["title_rows"] = list(range(1, head))
        table["title"] = " ".join(v.strip() for r in records[:head - 1] for v in r if v.strip())
    return {"blocks": [], "sections": [], "tables": [table]}
