"""Row context for PDF tables (section labels, a heading that changes part way down) and the engine reading it,
plus the leading-dot sub-part marker of spreadsheets. Every table is built here; no file is read, no model called."""

from __future__ import annotations

import copy

import pytest

from docket.documents.parsing.table_sections import apply_sections
from docket.documents.structure.build import assemble
from docket.intelligence.tables.engine import TableEngine, _Context, _matching
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import Filter
from docket.intelligence.tables.query import describe

MONTHLY = "Percent change from preceding month"
YEARLY = "Percent change from month one year ago"


def _cell(column, value, **extra):
    return {"column": column, "value": value, "value_type": "text", "locator": {}, **extra}


def _row(n, label, *values, **first):
    cells = [_cell(0, label, **first)] + [_cell(i, v) for i, v in enumerate(values, 1) if v is not None]
    return {"locator": {"parser_row": n}, "cells": cells}


def _pdf_table(*, subheading=True, ambiguous=True):
    rows = [
        _row(3, "Personal income:"),
        _row(4, "Current dollars", "0.4", "0.3"),
        _row(5, "Disposable personal income:"),
        _row(6, "Current dollars", "0.5", "0.2"),
        _row(7, "Chained (2017) dollars", "0.0", "-0.1") if ambiguous else _row(7, "Real dollars", "0.0", "-0.1"),
        _row(8, "Personal consumption expenditures (PCE):"),
        _row(9, "Current dollars", "0.3", "0.7"),
        _row(10, "Chained (2017) dollars", "-0.1", "0.4") if ambiguous else _row(10, "Real PCE", "-0.1", "0.4"),
        _row(11, "Price indexes:"),
        _row(12, "PCE", "0.4", "0.4"),
    ]
    if subheading:
        rows.append({"locator": {"parser_row": 13}, "cells": [
            _cell(0, "Price indexes:"), _cell(1, YEARLY, column_span=2)]})
        rows.append(_row(14, "PCE", "3.3", "3.4"))
        rows.append(_row(15, "PCE, excluding food and energy", "3.7", "3.6"))
    return {
        "columns": [
            {"index": 0, "name": "Column 1", "header_path": []},
            {"index": 1, "name": f"2023 / Aug. / {MONTHLY}", "header_path": ["2023", "Aug.", MONTHLY]},
            {"index": 2, "name": f"2023 / Sept. / {MONTHLY}", "header_path": ["2023", "Sept.", MONTHLY]},
        ],
        "header_basis": "parser_column_header", "rows": rows,
    }


def _read(table):
    """The table as stored (ids assigned), wrapped for the engine."""
    stored = assemble(
        {"evidence_version_id": "v1"}, "document", {"blocks": [], "sections": [], "tables": [copy.deepcopy(table)]}
    )["tables"][0]
    for row in stored["rows"]:
        row.update(coverage=1.0, passages=["chk"])
    return stored


def _ctx(table, kind="workbook"):
    return _Context("v1", {"kind": kind, "identity": {"file_name": "t.xlsx"}}, table, {})


def _engine():
    return TableEngine.__new__(TableEngine)


def _single(table, value, column, *, label="Column 1"):
    ctx = _ctx(table)
    return _engine()._single_row(ctx, [Filter(column=label, op="eq", value=value)], [ctx.column(column)])[0]


def _value(row, table, column):
    ctx = _ctx(table)
    wanted = ctx.column(column)
    return next(c["value"] for c in row["cells"] if c["column_id"] == wanted["id"])


# -- structure -----------------------------------------------------------------------------------------------


def test_section_labels_become_parents_of_the_rows_under_them():
    table = _pdf_table()
    found = apply_sections(table)
    assert found == {"sections": 4, "subheadings": 1}
    rows = {r["locator"]["parser_row"]: r for r in table["rows"]}
    assert rows[3]["role"] == "section" and "context" not in rows[3]  # still a row, with its cells
    assert rows[7]["context"] == {"path": ["Disposable personal income:"], "basis": "section_label_row", "source_row": 5}
    assert rows[10]["context"]["path"] == ["Personal consumption expenditures (PCE):"]
    assert rows[4]["context"]["path"] == ["Personal income:"]


def test_a_repeated_subheading_starts_a_new_heading_block():
    table = _pdf_table()
    apply_sections(table)
    assert [c["name"] for c in table["columns"][3:]] == [f"2023 / Aug. / {YEARLY}", f"2023 / Sept. / {YEARLY}"]
    assert [(c["block_origin"], c["header_block"]) for c in table["columns"][3:]] == [(1, 1), (2, 1)]
    rows = {r["locator"]["parser_row"]: r for r in table["rows"]}
    assert rows[13]["role"] == "subheading" and "header_block" not in rows[13]
    assert [c["column"] for c in rows[14]["cells"]] == [0, 3, 4]  # values filed under the new headings
    assert [c["value"] for c in rows[14]["cells"]] == ["PCE", "3.3", "3.4"]  # nothing changed or inferred
    assert rows[14]["header_block"] == 1 and rows[14]["context"]["path"] == ["Price indexes:"]
    assert [c["column"] for c in rows[12]["cells"]] == [0, 1, 2]  # rows above stay under the first headings


def test_a_table_without_either_layout_is_left_exactly_as_it_was():
    table = {
        "columns": [{"index": 0, "name": "Item", "header_path": ["Item"]},
                    {"index": 1, "name": "Qty", "header_path": ["Qty"]}],
        "header_basis": "parser_column_header",
        "rows": [_row(1, "bolt", "10"), _row(2, "nut", "40")],
    }
    before = copy.deepcopy(table)
    assert apply_sections(table) == {"sections": 0, "subheadings": 0}
    assert table == before


@pytest.mark.parametrize(
    "row, is_section",
    [
        (_row(99, "Total"), False),  # no colon
        (_row(99, "Note: see below", "1", "2"), False),  # has values
        (_row(99, "Summary:", "1", None), False),  # has a value
        (_row(99, "Services:"), True),
    ],
)
def test_only_a_text_label_ending_in_a_colon_with_empty_values_is_a_section(row, is_section):
    table = _pdf_table(subheading=False)
    table["rows"].insert(2, row)
    assert apply_sections(table)["sections"] == 4 + is_section


def test_subheading_is_not_read_when_it_does_not_cover_every_value_column_or_is_a_number():
    table = _pdf_table()
    table["rows"][-3]["cells"][1]["column_span"] = 1  # covers one of two value columns only
    assert apply_sections(table)["subheadings"] == 0
    table = _pdf_table()
    table["rows"][-3]["cells"][1]["value"] = "12.5"
    assert apply_sections(table)["subheadings"] == 0


def test_subheading_is_not_read_when_the_headings_have_no_part_to_replace():
    table = _pdf_table()
    for column in table["columns"][1:]:
        column["header_path"] = [MONTHLY]
    assert apply_sections(table)["subheadings"] == 0
    assert len(table["columns"]) == 3


# -- engine -----------------------------------------------------------------------------------------------------


@pytest.fixture()
def stored():
    table = _pdf_table()
    apply_sections(table)
    return _read(table)


def test_a_label_repeated_under_sections_is_told_apart_by_its_parent(stored):
    column = f"2023 / Aug. / {MONTHLY}"
    row = _single(stored, "Disposable personal income: / Chained (2017) dollars", column)
    assert _value(row, stored, column) == "0.0"
    row = _single(stored, "Personal consumption expenditures (PCE): / Chained (2017) dollars", column)
    assert _value(row, stored, column) == "-0.1"
    row = _single(stored, "Disposable personal income / Chained (2017) dollars", column)  # colon optional
    assert _value(row, stored, column) == "0.0"


def test_a_plain_ambiguous_label_is_still_refused(stored):
    with pytest.raises(Refusal) as caught:
        _single(stored, "Chained (2017) dollars", f"2023 / Aug. / {MONTHLY}")
    assert caught.value.code == "ambiguous_row"
    with pytest.raises(Refusal) as caught:  # a parent that does not hold the label matches nothing
        _single(stored, "Personal income: / Chained (2017) dollars", f"2023 / Aug. / {MONTHLY}")
    assert caught.value.code == "no_matching_row"


def test_a_label_printed_in_two_heading_blocks_is_the_row_of_the_column_asked_for(stored):
    assert _value(_single(stored, "PCE", f"2023 / Aug. / {MONTHLY}"), stored, f"2023 / Aug. / {MONTHLY}") == "0.4"
    assert _value(_single(stored, "PCE", f"2023 / Aug. / {YEARLY}"), stored, f"2023 / Aug. / {YEARLY}") == "3.3"
    # both blocks at once cannot be settled
    ctx = _ctx(stored)
    with pytest.raises(Refusal) as caught:
        _engine()._single_row(
            ctx, [Filter(column="Column 1", op="eq", value="PCE")],
            [ctx.column(f"2023 / Aug. / {MONTHLY}"), ctx.column(f"2023 / Aug. / {YEARLY}")],
        )
    assert caught.value.code == "ambiguous_row"


def test_old_headings_and_new_headings_are_different_columns(stored):
    ctx = _ctx(stored)
    assert ctx.column(f"2023 / Sept. / {YEARLY}")["header_block"] == 1
    with pytest.raises(Refusal) as caught:
        ctx.column("Sept.")
    assert caught.value.code == "unknown_column"


def test_the_description_names_rows_with_their_parent(stored):
    text = describe("T1", {"identity": {"file_name": "t.pdf"}}, stored)
    assert '"Disposable personal income: / Chained (2017) dollars"' in text
    assert '"Personal consumption expenditures (PCE): / Chained (2017) dollars"' in text
    assert "Parent / Label" in text
    plain = describe("T1", {"identity": {"file_name": "t.pdf"}}, _read({
        "columns": [{"index": 0, "name": "Item", "header_path": ["Item"]}],
        "header_basis": "first_non_empty_row", "rows": [_row(1, "bolt")]}))
    assert "Parent" not in plain


# -- leading-dot sub-part labels ---------------------------------------------------------------------------------


def _sheet_table(*labels):
    return _read({
        "columns": [{"index": 0, "name": "Area", "header_path": ["Area"]},
                    {"index": 1, "name": "2023", "header_path": ["2023"]}],
        "header_basis": "sheet_header_band",
        "rows": [_row(5 + i, label, str(i)) for i, label in enumerate(labels)],
    })


def test_a_leading_dot_sub_part_marker_is_ignored_when_comparing_labels_but_kept_in_the_cell():
    table = _sheet_table("South", ".Texas", ".Utah")
    ctx = _ctx(table)
    rows = _matching(ctx, [Filter(column="Area", op="eq", value="Texas")], every_row_must_be_decided=False)
    assert [r["cells"][0]["value"] for r in rows] == [".Texas"]  # the stored text is unchanged
    rows = _matching(ctx, [Filter(column="Area", op="eq", value=".Texas")], every_row_must_be_decided=False)
    assert len(rows) == 1


def test_a_dotted_and_a_plain_label_of_the_same_name_stay_ambiguous():
    table = _sheet_table("Texas", ".Texas")
    with pytest.raises(Refusal) as caught:
        _engine()._single_row(_ctx(table), [Filter(column="Area", op="eq", value="Texas")])
    assert caught.value.code == "ambiguous_row"


def test_a_leading_dot_before_a_digit_is_part_of_the_number_not_a_marker():
    table = _sheet_table("0.5", ".5")
    ctx = _ctx(table)
    rows = _matching(ctx, [Filter(column="Area", op="eq", value="5")], every_row_must_be_decided=False)
    assert [r["cells"][0]["value"] for r in rows] == []
