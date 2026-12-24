"""Synthetic, mechanism-based tests for round 2 of the table-path repair: plan-versus-question operation agreement,
typed column enumeration and the planner contract for composed operations, calendar-period month lists, completeness
scoped to the tables read, and the qualified-label referent rule. Every table here is invented; no model call."""

from __future__ import annotations

import pytest

from docket.intelligence.query import referents
from docket.intelligence.tables import agreement, periods
from docket.intelligence.tables.completeness import missing_measures
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import Aggregate, Filter, Lookup, Pairwise, Side, parse_plan
from docket.intelligence.tables.plan_schema import plan_json_schema

TABLE = {"columns": [{"name": "Item"}, {"name": "Q1"}, {"name": "Q2"}]}


def side(col, label="Widgets"):
    return Side(filters=[Filter(column="Item", op="eq", value=label)], column=col)


def diff():
    return Pairwise(table="t", operation="difference", left=side("Q2"), right=side("Q1"))


PCT = "By what percentage did widget sales change between Q1 and Q2?"


def test_wording_fixes_the_operation_family():
    assert agreement.asked_family(PCT) == "percent_change"
    assert agreement.asked_family("What was the percentage change in sales from 2023 to 2024?") == "percent_change"
    assert agreement.asked_family("How many times larger is A than B?") == "ratio"
    assert agreement.asked_family("What is the difference between Q1 and Q2 sales?") == "gap"
    assert agreement.asked_family("What share of sales came from widgets?") is None
    assert agreement.asked_family("Net income as a percentage of revenue?") is None
    assert agreement.asked_family("How many regions had more than 500 customers?") is None
    # percentage points are an absolute difference of two percentages, never a percent change
    assert agreement.asked_family("By how many percentage points did the margin change?") == "gap"


def test_difference_for_a_percentage_change_question_is_refused():
    with pytest.raises(Refusal) as err:
        agreement.check(diff(), PCT, TABLE)
    assert err.value.code == "plan_mismatch"


def test_a_single_aggregate_is_not_a_difference():
    plan = Aggregate(table="t", operation="sum", column="Q1")
    with pytest.raises(Refusal):
        agreement.check(plan, "What is the difference between Q1 and Q2 sales?", TABLE)
    agreement.check(diff(), "What is the difference between Q1 and Q2 sales?", TABLE)


def test_a_stored_percentage_column_is_a_valid_read():
    plan = Lookup(table="t", operation="lookup", filters=[Filter(column="Item", op="eq", value="Widgets")], columns=["Percent change"])
    agreement.check(plan, PCT, TABLE)
    plain = Lookup(table="t", operation="lookup", filters=[Filter(column="Item", op="eq", value="Widgets")], columns=["Q2"])
    with pytest.raises(Refusal):
        agreement.check(plain, PCT, TABLE)
    agreement.check(plain, PCT, TABLE, context=("Table 3. Percent change in sales",))


def test_unrelated_questions_are_not_checked():
    agreement.check(diff(), "How did widget sales compare in Q1 and Q2?", TABLE)


def test_difference_is_repaired_to_the_typed_percent_change_combine():
    data = {"operation": "difference", "table": "T1", "left": {"filters": [{"column": "Item", "op": "eq", "value": "Widgets"}], "column": "Q2"},
            "right": {"filters": [{"column": "Item", "op": "eq", "value": "Widgets"}], "column": "Q1"}}
    fixed, note = agreement.repair(data, PCT)
    assert fixed["operation"] == "combine" and fixed["combine"] == "percent_change"
    assert [p["columns"] for p in fixed["parts"]] == [["Q1"], ["Q2"]] and note["to"] == "percent_change"
    # no other question is rewritten
    assert agreement.repair(data, "What is the difference between Q1 and Q2 sales?") == (None, None)
    # a part that cannot be read as one cell is not guessed
    assert agreement.repair({**data, "left": {"column": "Q2"}}, PCT) == (None, None)


def test_combine_of_another_arithmetic_takes_the_kind_the_wording_asks_for():
    part = lambda c: {"operation": "lookup", "table": "T1", "filters": [{"column": "Item", "op": "eq", "value": "W"}], "columns": [c]}  # noqa: E731
    fixed, _ = agreement.repair({"operation": "combine", "combine": "difference", "parts": [part("Q1"), part("Q2")]}, PCT)
    assert fixed["combine"] == "percent_change"


def test_percent_change_exact_decimal_through_the_engine_combine():
    from decimal import Decimal

    assert (Decimal("394") - Decimal("351")) / Decimal("351") * 100 == Decimal("43") / Decimal("351") * 100


# ---- typed enumeration and planner contract
def test_schema_enumerates_the_listed_columns_and_rejects_an_invented_one():
    schema = plan_json_schema(1, combine=True, period_combines=True, columns=["Item", "Q1", "Q2"])
    text = str(schema)
    assert "'enum': ['Item', 'Q1', 'Q2']" in text
    free = plan_json_schema(1, combine=True)
    assert "'enum': ['Item', 'Q1', 'Q2']" not in str(free)


def test_prompt_plans_composed_operations_instead_of_none_when_combine_is_offered():
    from docket.prompts.query import TABLE_COMBINE_NOTE, TABLE_PLAN_SYSTEM_PROMPT
    from docket.intelligence.tables.query import _with_combine_rule

    base = TABLE_PLAN_SYSTEM_PROMPT
    assert 'for ratios, percentages of a total' in base
    changed = _with_combine_rule(base)
    assert 'for ratios, percentages of a total' not in changed and "percent_change" in changed
    assert "gap" in TABLE_COMBINE_NOTE and "margin" in TABLE_COMBINE_NOTE


def test_plan_call_offers_typed_columns_only_under_recovery():
    from docket.intelligence.tables.query import TableQuery

    seen = {}

    class Gateway:
        def generate(self, *, system="", prompt="", **options):
            seen["system"], seen["format"] = system, options["format"]
            return '{"operation": "none"}'

    class Engine:
        def table_context(self, *a):
            return []

    cols = [{"id": f"c{i}", "index": i, "name": n, "header_path": [n]} for i, n in enumerate(["Item", "Q1", "Q2"])]
    table = {"id": "t1", "sheet": None, "columns": cols, "rows": [{"id": "r", "cells": [{"column_id": "c0", "value": "Widgets"}]}]}
    record = {"identity": {"file_name": "f.docx", "evidence_version_id": "v"}, "tables": [table], "blocks": []}
    TableQuery(Engine(), Gateway(), recovery=True, typed_schema=True, combine=True)._plan_call("q", [("v", record, table)])
    assert "'enum': ['Item', 'Q1', 'Q2']" in str(seen["format"]) and 'for ratios, percentages of a total' not in seen["system"]
    TableQuery(Engine(), Gateway(), typed_schema=True, combine=True)._plan_call("q", [("v", record, table)])
    assert "'enum': ['Item', 'Q1', 'Q2']" not in str(seen["format"]) and 'for ratios, percentages of a total' in seen["system"]


# ---- calendar-period month lists
MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]


def test_every_month_of_the_named_year_is_the_period_asked_for():
    q = "What was the average monthly count in 2024?"
    assert not periods.month_list_incomplete(MONTHS, q)
    assert periods.month_list_incomplete(MONTHS[:11], q)  # eleven months are not the year
    assert periods.row_label_grounded("March", q, tuple(MONTHS))
    assert not periods.row_label_grounded("March", q, ("March", "April"))


def test_a_calendar_half_is_not_a_fiscal_half():
    assert not periods.month_list_incomplete(MONTHS[:6], "Total for the first half of 2024?")
    assert periods.month_list_incomplete(MONTHS[:6], "Total for the first half of the financial year 2024/25?")
    assert not periods.month_list_incomplete(MONTHS, "Total for the financial year 2024/25?")


# ---- completeness scoped to the tables read
def _tables():
    def col(i, n): return {"id": i, "name": n}
    def cell(c, v): return {"column_id": c, "value": v, "value_type": "number"}
    interval = {"id": "tA", "columns": [col("a0", "Task"), col("a1", "Interval")], "rows": [{"cells": [cell("a1", "4,000")]}]}
    spec = {"id": "tB", "columns": [col("b0", "Parameter"), col("b1", "HX-400"), col("b2", "HX-400L")], "rows": [{"cells": [cell("b1", "400"), cell("b2", "460")]}]}
    cont = {"id": "tC", "columns": [col("c0", "Destination"), col("c1", "Passengers")], "rows": [{"cells": [cell("c1", "399")]}]}
    read = {"id": "tD", "columns": [col("d0", "Destination / A"), col("d1", "Passengers / 53")], "rows": [{"cells": [cell("d1", "341")]}]}
    return {"v": {"tables": [interval, spec, cont, read]}}


def test_a_variant_code_column_of_another_table_is_not_a_measure_left_out():
    parts = [{"table": {"evidence_version_id": "v", "table_id": "tA"}, "operands": [{"column": "Interval"}]}]
    assert missing_measures("How many hours between seal inspections on the HX-400?", _tables(), parts, [["v"]]) == []


def test_the_continuation_of_the_table_that_was_read_is_not_a_measure_left_out():
    parts = [{"table": {"evidence_version_id": "v", "table_id": "tD"}, "operands": [{"column": "Passengers / 53"}]}]
    assert missing_measures("How many passengers flew to Lisbon?", _tables(), parts, [["v"]]) == []


def test_a_measure_of_another_table_is_still_reported():
    parts = [{"table": {"evidence_version_id": "v", "table_id": "tA"}, "operands": [{"column": "Interval"}]}]
    assert missing_measures("Report the interval and the passengers", _tables(), parts, [["v"]]) == ["Passengers"]


# ---- referent rule
TEXT = ("| Item | 2023 | 2022 |\n|---|---|---|\n| Current assets | | |\n| Assets | 84 | 70 |\n| Non-current assets | | |\n| Assets | 44 | 40 |\n")


class P:
    text = TEXT
    source_display_name = "f.pdf"


def test_a_qualified_label_does_not_name_the_bare_row():
    assert referents.check("What were the net assets at the end of 2023?", "x", [P()]) is None
    assert referents.check("What were the assets at the end of 2023?", "x", [P()]) is not None


def test_a_period_column_the_question_does_not_name_is_a_conflict():
    q = "By what percentage did sales change between the first and second quarters of 2025?"
    assert periods.column_period_conflict("Q1 2025", q) is None and periods.column_period_conflict("Q2 2025", q) is None
    assert periods.column_period_conflict("H1 2024", q) is not None  # another year
    assert periods.column_period_conflict("Q3 2025", q) is not None  # another quarter
    assert periods.column_period_conflict("Revenue", q) is None  # not a period heading
    assert periods.column_period_conflict("H2 2025", "What was the H1 2025 total?") is not None


# ---- a combined column covers the measures it names
def _costs():
    def col(i, n): return {"id": i, "name": n}
    def cell(c, v): return {"column_id": c, "value": v, "value_type": "number"}
    t = {"id": "tX", "columns": [col("x0", "Site"), col("x1", "Energy cost"), col("x2", "Maintenance cost"), col("x3", "Energy and maintenance")],
         "rows": [{"cells": [cell("x1", "665"), cell("x2", "590"), cell("x3", "1,255")]}]}
    return {"v": {"tables": [t]}}


def test_a_combined_column_covers_the_measures_it_names():
    parts = [{"table": {"evidence_version_id": "v", "table_id": "tX"}, "operands": [{"column": "Energy and maintenance"}]}]
    q = "What was the combined energy and maintenance cost at the Aberdeen site in 2024?"
    assert missing_measures(q, _costs(), parts, [["v"]]) == []


def test_a_single_measure_column_does_not_cover_the_other_measure():
    parts = [{"table": {"evidence_version_id": "v", "table_id": "tX"}, "operands": [{"column": "Energy cost"}]}]
    q = "What was the energy cost and the maintenance cost at the Aberdeen site in 2024?"
    assert missing_measures(q, _costs(), parts, [["v"]]) == ["Maintenance cost"]


def test_an_unrelated_wider_column_does_not_cover_a_measure():
    parts = [{"table": {"evidence_version_id": "v", "table_id": "tX"}, "operands": [{"column": "Site"}]}]
    q = "Report the energy cost and the maintenance cost for Aberdeen"
    assert missing_measures(q, _costs(), parts, [["v"]]) == ["Energy cost", "Maintenance cost"]
