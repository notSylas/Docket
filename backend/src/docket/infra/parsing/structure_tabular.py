"""Structured evidence for spreadsheets and CSV files (see `structure`).

Built from what the existing parsers already read: no second reading of the file
and no change to how it is chunked.
"""

from __future__ import annotations

from datetime import date, datetime, time
from decimal import Decimal

from openpyxl.utils import get_column_letter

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


def _sheet_table(sheet: SheetData) -> dict:
    used = set(sheet.headers) | {c.column for row in sheet.rows for c in row.cells}
    width = max(used, default=0)
    columns = []
    for column in range(1, width + 1):
        letter = get_column_letter(column)
        header = sheet.headers.get(column)
        columns.append({
            "index": column - 1, "letter": letter, "name": header or f"Column {letter}",
            "header_path": [header] if header else [],
        })
    rows = []
    for row in sheet.rows:
        cells = [_cell(c) for c in row.cells]
        letters = [get_column_letter(c.column) for c in row.cells]
        locator = {"sheet": sheet.name, "row": row.row, "range": f"{letters[0]}{row.row}:{letters[-1]}{row.row}"}
        if row.hidden:
            locator["hidden"] = True
        rows.append({"locator": locator, "cells": cells})
    return {
        "sheet": sheet.name, "columns": columns, "rows": rows,
        "header_basis": "first_non_empty_row", "header_row": sheet.header_row,
        "merged_ranges": sheet.merged_ranges, "hidden_columns": sheet.hidden_columns,
        "filtered": sheet.filtered,
    }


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
