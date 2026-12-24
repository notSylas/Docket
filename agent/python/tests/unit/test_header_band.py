"""Grouped (two- or three-row) header recovery for tables a layout parser returns without column-header flags. Structure only;
every refusing shape is the counterpart of an accepted one."""
from docket.documents.parsing.table_context import infer_header_band, promote_header, repeated_band


def cell(column, value, span=1, merged_from=None):
    out = {"column": column, "value": value, "locator": {}}
    if span > 1:
        out["column_span"] = span
    if merged_from is not None:
        out["merged_from_row"] = merged_from
    return out


def row(*cells, n=0):
    return {"cells": list(cells), "locator": {"parser_row": n}}


GROUP = row(cell(0, "Region"), cell(1, "Revenue (GBP thousands)", span=4), n=0)
LEAF = row(cell(0, "Region", merged_from=0), cell(1, "Q1"), cell(2, "Q2"), cell(3, "Q3"), cell(4, "Q4"), n=1)
BODY = [row(cell(0, name), *[cell(i + 1, str(v + 10 * i)) for i in range(4)], n=2 + k) for k, (name, v) in enumerate([("North", 400), ("South", 300), ("East", 200)])]


def test_group_heading_over_leaf_headings_is_recovered():
    found = infer_header_band([GROUP, LEAF, *BODY], 5)
    assert found["rows"] == 2 and found["numeric_columns"] == [1, 2, 3, 4]
    assert found["names"] == ["Region"] + [f"Revenue (GBP thousands) / Q{i}" for i in range(1, 5)]
    assert found["paths"][0] == ["Region"]  # a vertically merged heading is one name, not two


def test_two_plain_text_rows_without_a_group_heading_stay_data():
    second = row(cell(0, "Unit"), cell(1, "A"), cell(2, "B"), cell(3, "C"), cell(4, "D"), n=1)
    first = row(cell(0, "Region"), cell(1, "Q1"), cell(2, "Q2"), cell(3, "Q3"), cell(4, "Q4"), n=0)
    assert infer_header_band([first, second, *BODY], 5) is None


def test_group_span_not_recorded_by_the_parser_is_not_guessed():
    lost = row(cell(0, "Region"), cell(1, "Revenue (GBP thousands)"), n=0)  # columns 2..4 are not covered
    assert infer_header_band([lost, LEAF, *BODY], 5) is None


def test_a_title_cell_as_wide_as_the_table_is_not_a_group_heading():
    title = row(cell(0, "Revenue report", span=5), n=0)
    assert infer_header_band([title, LEAF, *BODY], 5) is None


def test_a_numeric_first_row_is_data():
    numbers = row(cell(0, "Total"), cell(1, "1"), cell(2, "2"), cell(3, "3"), cell(4, "4"), n=0)
    assert infer_header_band([GROUP, numbers, *BODY], 5) is None


def test_four_text_rows_are_too_many_to_read_as_one_header():
    extra = row(cell(0, "x"), cell(1, "a"), cell(2, "b"), cell(3, "c"), cell(4, "d"), n=1)
    assert infer_header_band([GROUP, extra, LEAF, LEAF, *BODY], 5) is None


def test_duplicate_paths_are_refused():
    same = row(cell(0, "Region", merged_from=0), cell(1, "Q1"), cell(2, "Q1"), cell(3, "Q3"), cell(4, "Q4"), n=1)
    # the two Q1 columns sit under one group heading, so both read "Revenue (GBP thousands) / Q1"
    assert infer_header_band([GROUP, same, *BODY], 5) is None


def test_missing_value_marker_in_the_header_is_refused():
    gap = row(cell(0, "Region", merged_from=0), cell(1, "Q1"), cell(2, "-"), cell(3, "Q3"), cell(4, "Q4"), n=1)
    assert infer_header_band([GROUP, gap, *BODY], 5) is None


def test_no_numeric_column_below_means_no_header():
    text = [row(cell(0, "N"), *[cell(i, "word") for i in range(1, 5)], n=2 + k) for k in range(3)]
    assert infer_header_band([GROUP, LEAF, *text], 5) is None


def test_too_few_body_rows_stay_data():
    assert infer_header_band([GROUP, LEAF, BODY[0]], 5) is None


def test_promotion_keeps_the_header_rows_and_the_path_of_every_column():
    table = {"columns": [{"index": i, "name": f"Column {i + 1}", "header_path": []} for i in range(5)],
             "rows": [GROUP, LEAF, *BODY], "header_basis": "none"}
    part: dict = {}
    promote_header(table, infer_header_band(table["rows"], 5), part)
    assert len(table["rows"]) == 3 and table["header_basis"] == "inferred_type_contrast"
    assert table["columns"][2]["header_path"] == ["Revenue (GBP thousands)", "Q2"]
    assert table["columns"][2]["header_provenance"]["from_rows"] == [0, 1]
    assert len(table["header_inference"]["rows"]) == 2 and part["inferred_header"]["rows"][1]["locator"]["parser_row"] == 1


def test_the_same_band_printed_again_is_recognised_and_a_different_one_is_not():
    table = {"columns": [{"name": "x"}] * 5, "rows": [GROUP, LEAF, *BODY], "header_basis": "none"}
    table["columns"] = [{"index": i, "name": f"Column {i + 1}", "header_path": []} for i in range(5)]
    promote_header(table, infer_header_band(table["rows"], 5), {})
    again = [row(cell(0, "region"), cell(1, "Revenue (GBP thousands)", span=4)), LEAF, *BODY]
    assert repeated_band(table, again, 5) == 2
    other = [row(cell(0, "Region"), cell(1, "Costs", span=4)), LEAF, *BODY]
    assert repeated_band(table, other, 5) == 0
    assert repeated_band(table, [LEAF], 5) == 0
