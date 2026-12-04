"""Structured evidence for spreadsheets and CSV files (see `structure`).

Built from what the existing parsers already read: no second reading of the file
and no change to how it is chunked.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import date, datetime, time
from decimal import Decimal

from openpyxl.utils import get_column_letter, range_boundaries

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


def _heading_cells(cells: list[CellData]) -> bool:
    return _text_only(cells) or _year_row(cells)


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

    data_at = next(
        (i for i, r in enumerate(rows) if len(_filled(r)) >= 2 and _has_number(_filled(r)) and not year_headings(i)),
        None,
    )
    if data_at is None:
        return None
    # Walk up from the first row of numbers: skip section/caption lines (one text cell),
    # then take the run of consecutive all-text rows.
    i, skipped = data_at - 1, 0
    while i >= 0 and len(_filled(rows[i])) <= 1 and _text_only(_filled(rows[i])):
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
    if not run or len(run) > _MAX_BAND_ROWS or any(not _heading_cells(_filled(rows[k])) for k in run):
        return None
    if len(_filled(rows[run[0]])) < 2:
        return None
    band_first = run[0]
    # Everything between the title row and the band must be text (captions), never numbers.
    preamble = rows[:band_first]
    if any(not _text_only(_filled(r)) for r in preamble):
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
    after = rows[run[-1] + 1 :][:_NUMBER_CHECK_ROWS]
    for row in after:
        cells = _filled(row)
        if len(cells) >= 2 and any(not paths[c.column - 1] for c in cells):
            return None  # data under a column that has no heading: not a safe reading
    return {
        "paths": paths, "provenance": provenance, "band_rows": [rows[k].row for k in run],
        "preamble": [{"row": r.row, "cells": {c.coordinate: _tidy(c.value) for c in _filled(r)}} for r in preamble],
        "first_data_index": run[-1] + 1,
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
    parents: dict[int, str]  # row number of a row under a section -> the section's label
    section_source: dict[int, int]  # row number of a row under a section -> the section row


def sheet_layout(sheet: SheetData) -> SheetLayout:
    band = _header_band(sheet)
    rows_in, _notes = _table_rows(sheet, band)
    width = max({c.column for row in rows_in for c in row.cells} | set(sheet.headers), default=0)
    sections: dict[int, str] = {}
    parents: dict[int, str] = {}
    source: dict[int, int] = {}
    current: tuple[int, str] | None = None
    for position, row in enumerate(rows_in):
        label = None if row.row == sheet.header_row else _section_label(row, width)
        following = rows_in[position + 1] if position + 1 < len(rows_in) else None
        if label is not None and following is not None and len(_filled(following)) >= 2:
            sections[row.row] = label
            current = (row.row, label)
            continue
        if current is not None:
            parents[row.row] = current[1]
            source[row.row] = current[0]
    return SheetLayout(band, {r.row for r in rows_in}, sections, parents, source)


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
        elif row.row in layout.parents:
            entry["context"] = {
                "path": [layout.parents[row.row]], "basis": "section_label_row",
                "source_row": layout.section_source[row.row],
            }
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
    headers = records[0] if has_header else []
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
        if (has_header and number == 1) or not any(v.strip() for v in record):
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
    return {"blocks": [], "sections": [], "tables": [table]}
