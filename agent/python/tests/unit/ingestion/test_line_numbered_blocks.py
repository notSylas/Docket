"""Line-numbered PDF tables (BEA layout): a block heading printed alone in the first column becomes the parent of
the rows below it, the label column is the one after the line numbers, and a printed "Table N." caption singles out
a table. Hand-built tables; no ingestion, no model."""

from __future__ import annotations

from docket.documents.parsing.table_sections import _line_numbered, apply_sections
from docket.intelligence.tables.units import is_label_column
from tests.unit.ingestion.test_table_block_grounding import PERCENT, _cell, _row

HEAD = "Change from preceding period in billions of dollars"


def _table(first_numbers=(1, 2, 3, 4)):
    columns = [{"index": 0, "name": "Line", "header_path": []}, {"index": 1, "name": "Label", "header_path": ["Label"]},
               {"index": 2, "name": "2024 / May", "header_path": ["2024", "May"]}]

    def line(n, label, value):
        return {"locator": {"parser_row": n}, "cells": [_cell(0, str(n)), _cell(1, label), _cell(2, value)]}

    def heading(n, text):
        return {"locator": {"parser_row": n}, "cells": [_cell(0, text), _cell(1, ""), _cell(2, "")]}

    return {"columns": columns, "header_basis": "parser_column_header", "rows": [
        line(1, "Goods", "5.0"), line(2, "Durable goods", "2.0"), heading(3, PERCENT),
        line(3, "Goods", "0.9"), line(4, "Durable goods", "2.3")]}


def test_line_numbers_are_recognised_only_when_they_count_up_from_one():
    assert _line_numbered(_table())
    years = _table()
    for row, year in zip((r for r in years["rows"] if r["cells"][0]["value"].isdigit()), (2016, 2017, 2018, 2019)):
        row["cells"][0]["value"] = str(year)
    assert not _line_numbered(years)


def test_a_block_heading_without_a_colon_becomes_the_parent_of_its_rows():
    table = _table()
    apply_sections(table)
    assert table["rows"][2]["role"] == "section"
    assert table["rows"][4]["context"]["path"] == [PERCENT]
    assert "context" not in table["rows"][0]
    assert not is_label_column(table["columns"][0]) and is_label_column(table["columns"][1])


def test_a_table_without_line_numbers_keeps_its_first_column_as_the_label_column():
    table = _table()
    for row in table["rows"]:
        row["cells"][0]["value"] = row["cells"][0]["value"] if not row["cells"][0]["value"].isdigit() else "x"
    apply_sections(table)
    assert is_label_column(table["columns"][0])
    assert all(r.get("role") != "section" for r in table["rows"])
