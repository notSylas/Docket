"""Phase 3-5 mechanisms: indentation hierarchy in workbooks, period sections and repeated headings in PDF tables, a heading
row for the row-label columns, "separately titled" neighbours that are not one split table, and text evidence composed with a
table result. Every table is built here; no model is called."""

from __future__ import annotations

from types import SimpleNamespace

import openpyxl
import pytest

from docket.core.config import settings
from docket.documents.parsing import structure_tabular as st
from docket.documents.parsing.table_sections import apply_sections, distinguish_repeated_headings
from docket.documents.parsing.xlsx_wrapper import XlsxParser
from docket.intelligence.tables import compose as compose_module
from docket.intelligence.tables import integrity


def _workbook(tmp_path, rows, name="t.xlsx", indent_cells=()):
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "S"
    for r, values in enumerate(rows, 1):
        for c, v in enumerate(values, 1):
            if v is not None:
                sheet.cell(r, c, v)
    for (r, c), n in indent_cells:
        sheet.cell(r, c).alignment = openpyxl.styles.Alignment(indent=n)
    path = tmp_path / name
    book.save(path)
    return XlsxParser().parse("x", path).sheets[0]


# -- workbook indentation ------------------------------------------------------------------------------------------

def test_leading_spaces_make_children_of_the_row_above_with_a_smaller_indent(tmp_path):
    rows = [["Line", "Description", "Amount"], [1, "Direct expenditure", 10], [2, "     Education services:", None],
            [3, "          Education", 4], [4, "          Libraries", 6], [5, "     Highways", 3]]
    sheet = _workbook(tmp_path, rows)
    layout = st.sheet_layout(sheet, evidence=True)
    assert layout.paths[4] == ["Direct expenditure", "Education services:"]
    assert layout.paths[6] == ["Direct expenditure"]  # a sibling of the section line, not under it
    table = st._sheet_table(sheet) if settings.spreadsheet_section_evidence else None
    assert table is None or table["rows"][2]["context"]["path"] == ["Direct expenditure", "Education services:"]


def test_alignment_indent_is_read_when_the_text_has_no_leading_spaces(tmp_path):
    rows = [["Field", "2012"], ["Math", 100], ["R1", 60], ["Other", 20], ["Physics", 80], ["R1", 50]]
    sheet = _workbook(tmp_path, rows, indent_cells=[((2, 1), 1), ((3, 1), 2), ((4, 1), 2), ((5, 1), 1), ((6, 1), 2)])
    layout = st.sheet_layout(sheet, evidence=True)
    assert layout.paths[3] == ["Math"] and layout.paths[6] == ["Physics"]  # "R1" repeats under different fields
    assert 2 not in layout.paths  # the parent keeps its own values and has no parent


def test_a_flat_column_states_no_hierarchy(tmp_path):
    sheet = _workbook(tmp_path, [["A", "B"], ["x", 1], ["y", 2], ["z", 3]])
    assert st.sheet_layout(sheet, evidence=True).paths == {}


def test_a_row_naming_the_label_columns_does_not_spoil_the_heading_band(tmp_path, monkeypatch):
    monkeypatch.setattr(settings, "heading_recovery", True)
    rows = [["Back to Contents"],
            [None, None, None, None, None, None],
            [None, None, None, "Weights", None, "Index"],
            [None, None, None, None, None, None],
            [None, None, None, "2026", None, "2025"],
            ["Weights", "Indices", None, None, None, None],
            ["CHZQ", "D7BT", "CPI overall", 1000, None, 139.8],
            ["CHZR", "D7BU", "01 Food", 109.6, None, 143.2]]
    sheet = _workbook(tmp_path, rows)
    band = st._gapped_band(sheet)
    assert band is not None
    names = [" / ".join(p) for p in band["paths"]]
    assert names[0] == "Weights" and names[1] == "Indices" and names[3] == "Weights / 2026" and names[5] == "Index / 2025"


# -- PDF tables ----------------------------------------------------------------------------------------------------

def _cell(column, value):
    return {"column": column, "value": value, "value_type": "text", "locator": {}}


def _row(n, label, *values):
    return {"locator": {"parser_row": n}, "cells": [_cell(0, label)] + [_cell(i, v) for i, v in enumerate(values, 1)]}


def _period_table():
    return {"columns": [{"index": 0, "name": "Period", "header_path": ["Period"]}, {"index": 1, "name": "Receipts", "header_path": ["Receipts"]}],
            "header_basis": "parser_column_header",
            "rows": [_row(1, "FY 2023"), _row(2, "September", "467,475"), _row(3, "Year-to-Date", "4,439,286"),
                     _row(4, "FY 2024"), _row(5, "September", "527,620"), _row(6, "Year-to-Date", "4,918,736")]}


def test_a_period_row_heads_the_rows_below_it_only_under_heading_recovery(monkeypatch):
    monkeypatch.setattr(settings, "heading_recovery", True)
    table = _period_table()
    apply_sections(table)
    assert [r.get("context", {}).get("path") for r in table["rows"]] == [None, ["FY 2023"], ["FY 2023"], None, ["FY 2024"], ["FY 2024"]]
    monkeypatch.setattr(settings, "heading_recovery", False)
    off = _period_table()
    apply_sections(off)
    assert all("context" not in r for r in off["rows"])


def test_a_bare_year_row_label_is_not_a_period_heading(monkeypatch):
    monkeypatch.setattr(settings, "heading_recovery", True)
    table = _period_table()
    table["rows"] = [_row(1, "2023"), _row(2, "September", "1")]
    apply_sections(table)
    assert all("context" not in r for r in table["rows"])


def test_repeated_column_headings_are_told_apart_by_position_and_nothing_is_dropped(monkeypatch):
    monkeypatch.setattr(settings, "heading_recovery", True)
    table = {"columns": [{"name": "Item"}, {"name": "Item"}, {"name": "2025"}, {"name": "Column 1"}, {"name": "Column 1"}]}
    assert distinguish_repeated_headings(table) == 1
    assert [c["name"] for c in table["columns"]] == ["Item", "Item (column 2)", "2025", "Column 1", "Column 1"]
    assert table["columns"][1]["printed_name"] == "Item"
    monkeypatch.setattr(settings, "heading_recovery", False)
    off = {"columns": [{"name": "Item"}, {"name": "Item"}]}
    assert distinguish_repeated_headings(off) == 0 and off["columns"][1]["name"] == "Item"


# -- neighbouring tables: one split table, or two statements -------------------------------------------------------

def _record(between):
    blocks = [
        {"kind": "table", "source_ref": "#/tables/0", "text": "", "locators": [{"page": 6}]},
        *[{"kind": k, "source_ref": f"#/texts/{i}", "text": t, "locators": [{"page": p}]} for i, (k, t, p) in enumerate(between)],
        {"kind": "table", "source_ref": "#/tables/1", "text": "", "locators": [{"page": 7}]},
    ]
    return {"blocks": blocks}, {"parts": [{"source_ref": "#/tables/1"}]}, {"parts": [{"source_ref": "#/tables/0"}]}


def test_a_title_and_closing_line_between_tables_make_them_separate_statements():
    record, later, earlier = _record([("paragraph", "See accompanying notes", 6), ("furniture", "4", 6), ("heading", "Statements of Cash Flows", 7)])
    assert integrity._separately_titled(record, later, earlier) is True


def test_only_furniture_and_a_running_header_between_tables_is_a_continuation():
    record, later, earlier = _record([("furniture", "4", 6), ("heading", "ACME, INC.", 7)])
    for page in (1, 2, 3):  # the running header is printed on every page
        record["blocks"].append({"kind": "heading", "source_ref": f"#/texts/h{page}", "text": "ACME, INC.", "locators": [{"page": page}]})
    assert integrity._separately_titled(record, later, earlier) is False


def test_a_continued_line_keeps_the_tables_together():
    record, later, earlier = _record([("heading", "Statements of Cash Flows (continued)", 7)])
    assert integrity._separately_titled(record, later, earlier) is False


# -- text evidence composed with a table result --------------------------------------------------------------------

def test_a_span_is_found_as_printed_and_not_inside_a_longer_number():
    find = compose_module._find
    assert find("exceeds $11,950. Otherwise", "11,950") is not None
    assert find("a total of 111,950 dollars", "11,950") is None
    assert find("a total of 11,9500 dollars", "11,950") is None
    assert find("not recognized as revenue", "not recognized") is not None
    assert find("recognized", "not recognized") is None
    assert find("unrecognized", "recognized") is None


def test_the_quote_is_the_sentence_that_holds_the_span():
    text = "First sentence. The Foundation transferred $10,706,812 and $624,137 to the Endowment. Last one."
    at = compose_module._find(text, "624,137")
    assert compose_module._sentence(text, *at).strip("…") == "The Foundation transferred $10,706,812 and $624,137 to the Endowment."


class _Engine:
    """Two authorized versions: one holds the spans, one is another document."""

    def __init__(self, chunks):
        self._chunks, self._session_factory = chunks, None
        self._reader = SimpleNamespace(record=lambda v, allowed: {"identity": {"file_name": self._chunks[v][0]}} if v in self._chunks else None)
        self._resolver = SimpleNamespace(resolve_many=lambda ids: [
            SimpleNamespace(chunk_id=i, citation_label=f"[doc #{i}]") for i in ids])


def test_a_span_is_located_only_in_an_authorized_version_of_the_named_document(monkeypatch):
    chunk = SimpleNamespace(chunk_id="c1", text="The credit is not allowed if investment income exceeds $11,950.")
    monkeypatch.setattr(compose_module, "load_chunks", lambda session, version: [chunk] if version == "v1" else [])

    class _Ctx:
        def __enter__(self):
            return None

        def __exit__(self, *a):
            return False

    engine = _Engine({"v1": ("rev_proc.pdf",)})
    engine._session_factory = _Ctx
    hits, why = compose_module.locate(engine, "rev_proc.pdf", "11,950", {"v1"})
    assert why is None and hits[0].citation == "[doc #c1]" and "$11,950" in hits[0].quote
    assert compose_module.locate(engine, "rev_proc.pdf", "99,999", {"v1"})[1] is not None  # not stated
    assert compose_module.locate(engine, "rev_proc.pdf", "11,950", set())[1] is not None  # not authorized: no version in scope
    assert compose_module.locate(engine, "other.pdf", "11,950", {"v1"})[1] is not None  # a different document


def test_a_sum_of_stated_figures_is_computed_by_code_and_cited_per_term(monkeypatch):
    chunk = SimpleNamespace(chunk_id="c1", text="The Foundation transferred $10,706,812 donor gifts and $624,137 Foundation gifts.")
    monkeypatch.setattr(compose_module, "load_chunks", lambda session, version: [chunk])

    class _Ctx:
        def __enter__(self):
            return None

        def __exit__(self, *a):
            return False

    engine = _Engine({"v1": ("statements.pdf",)})
    engine._session_factory = _Ctx
    outcome = compose_module.TableOutcome("answered", {}, "table part", [], "statements.pdf")
    got = compose_module.compose(outcome, [compose_module.Component("figure_sum", "statements.pdf", ["10,706,812", "624,137"], "Transferred")], engine, {"v1"})
    assert got.supported and "= 11,330,949" in got.outcome.answer and got.outcome.answer.startswith("table part")
    assert got.components[0]["value"] == "11330949" and len(got.components[0]["terms"]) == 2
    bad = compose_module.compose(outcome, [compose_module.Component("figure_sum", "statements.pdf", ["10,706,812", "777"], None)], engine, {"v1"})
    assert not bad.supported and bad.outcome.answer == "table part"  # one term is not stated: nothing is composed
