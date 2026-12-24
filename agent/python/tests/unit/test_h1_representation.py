"""H1 (doc 46): source-supported section hierarchy, unit provenance, missing-value kinds, one-word heading grounding.
Synthetic workbooks and dicts only; no model, no real library. Every behaviour is opt-in and the default is unchanged."""
from __future__ import annotations

import openpyxl
import pytest
from openpyxl.styles import Alignment, Font

from docket.core.config import settings
from docket.documents.parsing.structure_tabular import extract_workbook
from docket.documents.parsing.xlsx_wrapper import XlsxParser
from docket.intelligence.tables.question import block_row
from docket.intelligence.tables.units import measure_tokens, missing_kind, unit_info


def book(path, rows, *, bold=(), indent=None, merge=()):
    """rows: (label, values|None). Header 'Line item', FY1..FY2 in row 1 (a title and a unit line above it)."""
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "S"
    ws["A1"] = "Operating budget"
    ws["A2"] = "(in thousands of dollars)"
    ws.append([])
    ws.append(["Line item", "FY1", "FY2"])
    n = 5
    for label, values in rows:
        ws[f"A{n}"] = label
        for col, v in zip("BC", values or ()):
            ws[f"{col}{n}"] = v
        if label in bold:
            ws[f"A{n}"].font = Font(bold=True)
        if indent and label in indent:
            ws[f"A{n}"].alignment = Alignment(indent=indent[label])
        if label in merge:
            ws.merge_cells(f"A{n}:C{n}")
        n += 1
    wb.save(path)
    return XlsxParser().parse("s", path)


def paths(parsed, monkeypatch, *, on=True):
    monkeypatch.setattr(settings, "spreadsheet_section_evidence", on)
    table = extract_workbook(parsed)["tables"][0]
    return {(r["cells"][0]["value"]): (r.get("context") or {}).get("path") for r in table["rows"]}, table


BLOCKS = [("Income", None), ("Fees", (10, 20)), ("Grants", (5, 6)), ("Total income", (15, 26)),
          ("Costs", None), ("Staff", (7, 8)), ("Grants", (1, 2)), ("Total costs", (8, 10))]


def test_default_keeps_unmerged_labels_as_rows_with_missing_values(tmp_path, monkeypatch):
    got, table = paths(book(tmp_path / "a.xlsx", BLOCKS), monkeypatch, on=False)
    assert all(v is None for v in got.values()) and not any(r.get("role") == "section" for r in table["rows"])


def test_subtotal_arithmetic_is_enough_evidence_and_repeated_labels_get_distinct_paths(tmp_path, monkeypatch):
    got, table = paths(book(tmp_path / "a.xlsx", BLOCKS), monkeypatch)
    sections = [r for r in table["rows"] if r.get("role") == "section"]
    assert [r["cells"][0]["value"] for r in sections] == ["Income", "Costs"]
    assert all(r["section_evidence"][0].startswith("subtotal_row:") for r in sections)
    grants = [r for r in table["rows"] if r["cells"][0]["value"] == "Grants"]
    assert [g["context"]["path"] for g in grants] == [["Income"], ["Costs"]]
    assert grants[0]["locator"]["row"] != grants[1]["locator"]["row"] and grants[0]["locator"]["cell" if "cell" in grants[0]["locator"] else "row"]
    assert grants[0]["context"]["basis"] == "section_row_layout_evidence"


def test_reordering_the_blocks_keeps_every_label_under_its_own_section(tmp_path, monkeypatch):
    swapped = BLOCKS[4:] + BLOCKS[:4]
    _, table = paths(book(tmp_path / "a.xlsx", swapped), monkeypatch)
    by = {(r["context"]["path"][0], r["cells"][0]["value"]) for r in table["rows"] if r.get("context")}
    assert ("Income", "Grants") in by and ("Costs", "Grants") in by and ("Costs", "Staff") in by


def test_a_label_with_blank_values_inside_a_block_is_not_a_section(tmp_path, monkeypatch):
    rows = [("Income", None), ("Fees", (10, 20)), ("Pending item", None), ("Grants", (5, 6)), ("Total income", (15, 26))]
    got, table = paths(book(tmp_path / "a.xlsx", rows), monkeypatch)
    assert got["Pending item"] == ["Income"] and not [r for r in table["rows"] if r.get("role") == "section" and r["cells"][0]["value"] == "Pending item"]


def test_a_blank_valued_row_with_no_evidence_and_no_total_stays_a_data_row(tmp_path, monkeypatch):
    rows = [("Fees", (10, 20)), ("Waived fees", None), ("Grants", (5, 6)), ("Misc", (1, 2))]
    got, table = paths(book(tmp_path / "a.xlsx", rows), monkeypatch)
    assert all(v is None for v in got.values()) and not any(r.get("role") == "section" for r in table["rows"])


def test_bold_label_is_evidence_without_any_total_line(tmp_path, monkeypatch):
    rows = [("Group A", None), ("x", (1, 2)), ("y", (3, 4)), ("Group B", None), ("x", (5, 6))]
    got, table = paths(book(tmp_path / "a.xlsx", rows, bold={"Group A", "Group B"}), monkeypatch)
    xs = [r["context"]["path"] for r in table["rows"] if r["cells"][0]["value"] == "x"]
    assert xs == [["Group A"], ["Group B"]]


def test_nested_sections_follow_indentation_only(tmp_path, monkeypatch):
    rows = [("Top", None), ("Sub", None), ("leaf", (1, 2)), ("leaf2", (3, 4)), ("Sub2", None), ("leaf", (5, 6))]
    _, table = paths(book(tmp_path / "a.xlsx", rows, bold={"Top", "Sub", "Sub2"}, indent={"Sub": 1, "Sub2": 1, "leaf": 2, "leaf2": 2}), monkeypatch)
    leaves = [r["context"]["path"] for r in table["rows"] if r["cells"][0]["value"] == "leaf"]
    assert leaves == [["Top", "Sub"], ["Top", "Sub2"]]
    # without indent evidence the same layout is flat: no nesting is invented
    _, flat = paths(book(tmp_path / "b.xlsx", rows, bold={"Top", "Sub", "Sub2"}), monkeypatch)
    assert [r["context"]["path"] for r in flat["rows"] if r["cells"][0]["value"] == "leaf"] == [["Sub"], ["Sub2"]]


def test_annual_and_year_to_date_rows_sharing_a_year_keep_their_category(tmp_path, monkeypatch):
    rows = [("Annual", None), (2024, (10, 20)), (2025, (11, 21)), ("Year to date", None), (2024, (1, 2)), (2025, (3, 4))]
    _, table = paths(book(tmp_path / "a.xlsx", rows, bold={"Annual", "Year to date"}), monkeypatch)
    got = [(r["context"]["path"][0], r["cells"][0]["value"]) for r in table["rows"] if r.get("context")]
    assert got == [("Annual", 2024), ("Annual", 2025), ("Year to date", 2024), ("Year to date", 2025)]


def test_merged_sections_are_unchanged_with_the_flag_on(tmp_path, monkeypatch):
    rows = [("Annual", None), (2024, (1, 2)), ("YTD", None), (2024, (3, 4))]
    on, _ = paths(book(tmp_path / "a.xlsx", rows, merge={"Annual", "YTD"}), monkeypatch, on=True)
    off, _ = paths(book(tmp_path / "b.xlsx", rows, merge={"Annual", "YTD"}), monkeypatch, on=False)
    assert on == off


# ---------------------------------------------------------------------------------------------------------------
# units
# ---------------------------------------------------------------------------------------------------------------
COL = {"id": "c1", "name": "Amount", "header_path": ["Amount"]}
ROW = {"id": "r1", "cells": []}


def info(*, header=None, lines=(), cell=None):
    column = {**COL, "header_path": [header] if header else [], "name": header or "Amount"}
    return unit_info({"preamble": []}, column, ROW, cell, table_lines=list(lines))


@pytest.mark.parametrize("text, expected", [
    ("(in thousands of dollars)", set()), ("in thousands", set()), ("(in)", {"in"}), ("(m)", {"m"}),
    ("(mm)", {"mm"}), ("(a)", {"a"}), ("(Thousand Megawatthours)", {"megawatthours"}),
])
def test_prepositions_are_not_units(text, expected):
    from docket.intelligence.tables.units import _PAREN_RE
    parts = _PAREN_RE.findall(text) or [text]
    assert set().union(*(measure_tokens(p) for p in parts)) == expected


def test_in_thousands_of_dollars_states_scale_and_currency_not_inches():
    got = info(lines=["Budget (in thousands of dollars)"])
    assert got.status == "stated" and str(got.unit) == "USD thousands"
    assert got.sources[0]["text"] == "in thousands of dollars" and got.sources[0]["scope"] == "table"


def test_unit_in_a_title_line_and_in_a_header_are_both_recovered_and_attributed():
    assert str(info(lines=["Monthly rainfall by station, 2025 (mm)"]).unit) == "mm"
    got = info(header="Revenue (EUR)")
    assert got.status == "stated" and str(got.unit) == "EUR" and got.sources[0]["scope"] == "column"


def test_conflicting_declarations_are_reported_not_resolved():
    got = info(lines=["(in thousands of dollars)", "(in millions of dollars)"])
    assert got.status == "conflict" and got.unit is None and got.conflicts == ("scale: millions, thousands",)
    got = info(header="Revenue (EUR)", lines=["(in thousands of dollars)"])
    assert got.status == "conflict" and any(c.startswith("currency") for c in got.conflicts)


def test_agreeing_declarations_and_different_kinds_combine():
    assert str(info(header="Revenue (USD)", lines=["(in thousands of dollars)"]).unit) == "USD thousands"
    assert str(info(lines=["(in thousands of dollars)", "(thousands of dollars)"]).unit) == "USD thousands"


def test_nothing_stated_means_not_stated_never_inferred():
    got = info(header="Population", lines=["Annual Estimates of the Resident Population (as of July 1)", "(a)"])
    assert got.status == "not_stated" and got.unit is None and got.sources == ()


def test_missing_kinds_are_named_and_never_zero():
    cell = lambda v: {"column_id": "c", "value": v, "value_type": "text" if v is not None else "empty"}  # noqa: E731
    assert missing_kind(None) == "empty" and missing_kind(cell(None)) == "empty"
    assert missing_kind(cell("N/A")) == "not_applicable" and missing_kind(cell("(D)")) == "suppressed"
    assert missing_kind(cell("TBD")) == "unknown_marker"


# ---------------------------------------------------------------------------------------------------------------
# one-word heading grounding (R3, opt-in)
# ---------------------------------------------------------------------------------------------------------------
def _table(spec):
    rows = []
    for i, (parent, label) in enumerate(spec):
        rows.append({"id": f"r{i}", "cells": [{"column_id": "c0", "value": label}], "context": {"path": [parent]}})
    return {"columns": [{"id": "c0", "name": "Period", "index": 0}], "rows": rows}


def test_one_word_unique_heading_overlap_grounds_only_when_asked_for():
    table = _table([("Annual Totals", "2024"), ("Year to Date", "2024"), ("Annual Totals", "2019")])
    words = ["annual", "coal", "generation", "from", "2019", "to", "2024"]
    assert block_row("Annual Totals / 2024", words, table) is None  # default: three words are needed
    assert block_row("Annual Totals / 2024", words, table, 1) is not None


def test_a_word_shared_by_several_candidate_headings_does_not_single_one_out():
    table = _table([("Annual Totals", "2024"), ("Annual Estimates", "2024")])
    assert block_row("Annual Totals / 2024", ["annual", "figures", "for", "2024"], table, 1) is None
