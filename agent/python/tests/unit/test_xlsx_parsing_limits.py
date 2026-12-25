"""Workbook budgets (SAF-02, RI-012) and the reading defects RI-013 to RI-019."""
import json

import openpyxl
import pytest
from openpyxl.chart import BarChart, Reference

from docket.documents.parsing import xlsx_budget
from docket.documents.parsing.structure_tabular import extract_workbook
from docket.documents.parsing.tokens import get_token_counter
from docket.documents.parsing.xlsx_chunker import chunk_workbook
from docket.documents.parsing.xlsx_context import build_sheet_contexts
from docket.documents.parsing.xlsx_wrapper import ParseError, XlsxParser, _is_percentage, _scaling_hint


def parse(tmp_path, build, name="book.xlsx"):
    book = openpyxl.Workbook()
    build(book)
    path = tmp_path / name
    book.save(path)
    return XlsxParser().parse("s", path)


def chunks(parsed):
    return chunk_workbook(parsed, counter=get_token_counter(), max_tokens=500)[1]


@pytest.mark.parametrize("build, message", [
    (lambda ws: ws.__setitem__("XFD1048576", 1), "too many rows and columns"),
    (lambda ws: ws.merge_cells("A1:Z100000"), "merged ranges"),
])
def test_a_small_file_declaring_a_huge_sheet_is_refused_before_openpyxl_loads_it(tmp_path, monkeypatch, build, message):
    book = openpyxl.Workbook()
    book.active["A1"] = "x"
    if "merged" in message:
        book.active.merged_cells.add("A1:Z100000")  # written to the file without creating every cell here
    else:
        build(book.active)
    path = tmp_path / "bomb.xlsx"
    book.save(path)
    loaded = []
    monkeypatch.setattr(openpyxl, "load_workbook", lambda *a, **k: loaded.append(a))
    with pytest.raises(ParseError, match=message):
        XlsxParser().parse("s", path)
    assert loaded == []


def test_expanded_size_and_cell_count_are_bounded(tmp_path, monkeypatch):
    book = openpyxl.Workbook()
    for row in range(1, 51):
        book.active.append([row])
    path = tmp_path / "b.xlsx"
    book.save(path)
    xlsx_budget.check_workbook_budget(path)
    monkeypatch.setattr(xlsx_budget, "MAX_CELLS", 10)
    with pytest.raises(xlsx_budget.WorkbookTooLargeError, match="cells"):
        xlsx_budget.check_workbook_budget(path)
    monkeypatch.setattr(xlsx_budget, "MAX_UNCOMPRESSED_BYTES", 100)
    with pytest.raises(xlsx_budget.WorkbookTooLargeError, match="expands"):
        xlsx_budget.check_workbook_budget(path.read_bytes())


def test_a_row_of_uncached_formulas_is_kept_and_reported(tmp_path):
    def build(book):
        book.active.append(["Item", "Amount"])
        book.active.append(["Rent", 10])
        book.active.append(["=A2", "=B2*2"])
    sheet = parse(tmp_path, build).sheets[0]
    assert [r.row for r in sheet.rows] == [2, 3]
    assert [c.error_text for c in sheet.rows[1].cells] == ["#CACHE_MISSING"] * 2


def test_a_headerless_sheet_keeps_its_first_row(tmp_path):
    def build(book):
        book.active.append(["Rent", 1200])
        book.active.append(["Power", 300])
    parsed = parse(tmp_path, build)
    sheet = parsed.sheets[0]
    assert sheet.header_row is None and sheet.headers == {} and [r.row for r in sheet.rows] == [1, 2]
    assert "Column B: 1200" in chunks(parsed)[0].text
    assert extract_workbook(parsed)["tables"][0]["header_basis"] == "none"


@pytest.mark.parametrize("header", [["Item", 2024, 2025], ["Item", "Amount"], ["No", 1, 2, 3]])
def test_heading_rows_with_years_or_column_numbers_are_still_headings(tmp_path, header):
    def build(book):
        book.active.append(header)
        book.active.append(["Rent"] + [5] * (len(header) - 1))
    assert parse(tmp_path, build).sheets[0].header_row == 1


@pytest.mark.parametrize("number_format, value, percent, scale", [
    ("0%", 0.2, True, None),
    ('0.0"%"', 12.5, False, None),
    ("0\\%", 12.5, False, None),
    ('0;"loss %"0', -1, False, None),
    ("#,##0,", 5000, False, "thousands"),
    ('#,##0,"K"', 5000, False, "thousands"),
    ("#,##0,,_)", 5e6, False, "millions"),
    ("#,##0,.0", 5000, False, "thousands"),
    ("#,##0.00", 5000, False, None),
    ('[>=1000]0.0,"k";0', 5000, False, "conditional display format (not interpreted)"),
])
def test_number_formats(number_format, value, percent, scale):
    assert _is_percentage(number_format, value) is percent
    assert _scaling_hint(number_format, value) == scale


def test_hidden_sheets_and_column_ranges_are_labelled(tmp_path):
    def build(book):
        ws = book.active
        ws.append(["Item", "Cost", "Margin", "Note"])
        ws.append(["Rent", 1, 2, "ok"])
        ws.column_dimensions.group("B", "C", hidden=True)
        old = book.create_sheet("Old")
        old.append(["Item", "Cost"])
        old.append(["Gas", 9])
        old.sheet_state = "hidden"
    parsed = parse(tmp_path, build)
    assert parsed.sheets[0].hidden_columns == ["B", "C"] and parsed.sheets[1].hidden
    shown, hidden = chunks(parsed)
    assert "Margin: 2 (hidden column)" in shown.text and "Note: ok" in shown.text
    assert "hidden sheet" in hidden.text
    assert extract_workbook(parsed)["tables"][1]["hidden_sheet"] is True


def test_a_note_that_names_a_sheet_stays_with_that_sheet(tmp_path):
    def build(book):
        uk = book.active
        uk.title = "UK"
        uk.append(["Item", "Cost"])
        uk.append(["Rent", 1])
        india = book.create_sheet("India")
        india.append(["Item", "Cost"])
        india.append(["Rent", 2])
        notes = book.create_sheet("Notes")
        notes.append(["Note"])
        notes.append(["UK currency is GBP"])
        notes.append(["India currency is INR"])
        notes.append(["Fiscal period starts in April"])
    contexts = build_sheet_contexts(parse(tmp_path, build))
    assert "UK currency is GBP" in contexts["UK"] and "India currency is INR" not in contexts["UK"]
    assert "India currency is INR" in contexts["India"] and "UK currency is GBP" not in contexts["India"]
    assert all("Fiscal period starts in April" in contexts[n] for n in ("UK", "India"))


def test_charts_are_reported_as_not_indexed(tmp_path):
    def build(book):
        ws = book.active
        ws.append(["Item", "Cost"])
        ws.append(["Rent", 1])
        chart = BarChart()
        chart.add_data(Reference(ws, min_col=2, min_row=1, max_row=2), titles_from_data=True)
        ws.add_chart(chart, "D2")
        only = book.create_sheet("Dashboard")
        another = BarChart()
        another.add_data(Reference(ws, min_col=2, min_row=1, max_row=2))
        only.add_chart(another, "A1")
    parsed = parse(tmp_path, build)
    first, second = chunks(parsed)
    assert "1 chart(s) that are not indexed" in first.text
    assert second.text == "Sheet: Dashboard | Not indexed: 1 chart(s)"
