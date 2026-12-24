"""Spreadsheet chunks carry the structured heading path and the section a row sits under; section rows of
a sheet become ``role: "section"`` parents in the table record. Synthetic workbooks, no model."""

from __future__ import annotations

import openpyxl

from docket.documents.parsing.structure_tabular import extract_workbook, sheet_layout
from docket.documents.parsing.xlsx_chunker import chunk_workbook
from docket.documents.parsing.xlsx_wrapper import XlsxParser


def _book(path, *, merge_sections=True):
    """Title row, unit caption, two-row heading band, then sections each holding a row for the same period."""
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "T"
    sheet["A1"] = "Net generation by source"
    sheet.merge_cells("A1:D1")
    sheet["A2"] = "(Thousand Megawatthours)"
    sheet.merge_cells("A2:D2")
    sheet["A3"], sheet["B3"] = "Period", "Utility Scale"
    sheet.merge_cells("B3:C3")
    sheet["D3"] = "Total"
    sheet["B4"], sheet["C4"] = "Coal", "Natural Gas"
    sheet["D4"] = "All"
    sheet.merge_cells("D3:D4")
    sheet.merge_cells("A3:A4")
    rows = [
        ("Annual Totals", None), (2024, (10, 20, 30)), (2025, (11, 21, 32)),
        ("Year to Date", None), (2024, (1, 2, 3)), (2025, (4, 5, 9)),
    ]
    n = 5
    for label, values in rows:
        sheet[f"A{n}"] = label
        if values is None and merge_sections:
            sheet.merge_cells(f"A{n}:D{n}")
        for col, value in zip("BCD", values or ()):
            sheet[f"{col}{n}"] = value
        n += 1
    book.save(path)
    return path


def _parse(path):
    return XlsxParser().parse("s", path)


def test_chunk_text_carries_the_heading_path_and_the_section(tmp_path):
    parsed = _parse(_book(tmp_path / "a.xlsx"))
    _units, chunks = chunk_workbook(parsed)
    by_row = {c.text.split("\n")[0]: c.text for c in chunks}
    ytd = next(t for h, t in by_row.items() if "Row: 10" in h)
    assert "| Section: Year to Date" in ytd.split("\n")[0]
    assert "Utility Scale / Natural Gas: 5" in ytd
    assert "Total: 9" in ytd
    annual = next(t for h, t in by_row.items() if "Row: 7" in h)
    assert "Section: Annual Totals" in annual and "Period: 2025" in annual


def test_stored_cell_text_and_coordinates_are_unchanged(tmp_path):
    parsed = _parse(_book(tmp_path / "a.xlsx"))
    (table,) = extract_workbook(parsed)["tables"]
    row = next(r for r in table["rows"] if r["locator"]["row"] == 10)
    assert [c["value"] for c in row["cells"] if c["column"] == 0] == [2025]
    assert row["cells"][0]["locator"] == {"cell": "A10"}
    assert row["context"] == {"path": ["Year to Date"], "basis": "section_label_row", "source_row": 8}


def test_section_rows_get_the_section_role_and_parent_the_rows_below(tmp_path):
    (table,) = extract_workbook(_parse(_book(tmp_path / "a.xlsx")))["tables"]
    roles = {r["locator"]["row"]: r.get("role") for r in table["rows"]}
    assert roles[5] == "section" and roles[8] == "section" and roles[6] is None
    paths = {r["locator"]["row"]: (r.get("context") or {}).get("path") for r in table["rows"]}
    assert paths[6] == paths[7] == ["Annual Totals"] and paths[9] == paths[10] == ["Year to Date"]
    assert paths[5] is None


def test_a_label_with_empty_cells_that_is_not_merged_is_not_a_section(tmp_path):
    (table,) = extract_workbook(_parse(_book(tmp_path / "a.xlsx", merge_sections=False)))["tables"]
    assert all("role" not in r and "context" not in r for r in table["rows"])
    _units, chunks = chunk_workbook(_parse(tmp_path / "a.xlsx"))
    assert all("Section:" not in c.text for c in chunks)


def test_layout_of_a_sheet_without_sections_is_unchanged(tmp_path):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.append(["Name", "Value", "Other"])
    sheet.append(["a", 1, 2])
    sheet.append(["b", 3, 4])
    book.save(tmp_path / "p.xlsx")
    parsed = _parse(tmp_path / "p.xlsx")
    layout = sheet_layout(parsed.sheets[0])
    assert layout.band is None and not layout.sections and not layout.parents
    _units, chunks = chunk_workbook(parsed)
    assert chunks[0].text == "Sheet: Sheet | Row: 2\nName: a\nValue: 1\nOther: 2"
