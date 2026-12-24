from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.query import describe, rebind_row_filters

TABLE = {
    "id": "t1", "sheet": "S",
    "columns": [{"id": "c0", "name": "Size", "index": 0}, {"id": "c1", "name": "Average (dollars)", "index": 1}],
    "rows": [
        {"locator": {"row": 3}, "context": {"path": ["Size of income"]},
         "cells": [{"column_id": "c0", "value": "All returns", "value_type": "text"}, {"column_id": "c1", "value": "1,234", "value_type": "number"}]},
    ],
}
RECORD = {"identity": {"file_name": "f.xlsx"}}


def _plan(column, value):
    return parse_plan({"operation": "lookup", "table": "t1", "columns": ["Average (dollars)"],
                       "filters": [{"column": column, "op": "eq", "value": value}]})


def test_row_name_written_into_the_column_slot_moves_to_the_row_name_column():
    fixed = rebind_row_filters(_plan("Size of income / All returns", "Size of income / All returns"), TABLE)
    assert fixed.filters[0].column == "Size" and fixed.filters[0].value == "Size of income / All returns"


def test_nothing_moves_when_the_value_is_not_a_printed_row_name_or_the_column_is_real():
    plan = _plan("Size of income / Other", "Size of income / Other")
    assert rebind_row_filters(plan, TABLE) is plan
    real = _plan("Size", "Size of income / All returns")
    assert rebind_row_filters(real, TABLE) is real


def test_source_bound_presentation_names_each_columns_role():
    plain = describe("T1", RECORD, TABLE, "q")
    bound = describe("T1", RECORD, TABLE, "q", source_bound=True)
    assert "ROW NAMES" not in plain and "FIGURES" not in plain
    assert "ROW NAMES" in bound and "FIGURES" in bound
