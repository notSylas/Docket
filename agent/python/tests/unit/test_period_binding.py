"""`table_period_binding`: month rows, fiscal years, actual/budget (synthetic records)."""

import pytest

from docket.prompts.query import TABLE_COMBINE_NOTE, TABLE_PERIOD_COMBINE_NOTE
from docket.intelligence.tables import combine, periods, query
from docket.intelligence.tables.plan_schema import plan_json_schema


def record(name, months=("Apr", "May", "Jun", "Q1 subtotal", "Jul"), note=None):
    rows = [{"cells": [{"value": m}]} for m in months]
    tables = [{"sheet": "Monthly Revenue", "rows": rows}]
    if note:
        tables.append({"sheet": "Notes", "rows": [{"cells": [{"value": "Fiscal year"}, {"value": note}]}]})
    return {"identity": {"file_name": name}, "tables": tables}


@pytest.mark.parametrize("value,question,ok", [
    ("Jun", "revenue in June 2024?", True),
    ("Jun", "revenue in July 2024?", False),
    ("TOTAL (Apr-Sep)", "total revenue for April to September 2025", True),
    ("TOTAL (Apr-Sep)", "total revenue for April to June 2025", False),
    ("Q1 subtotal", "What was Q1 revenue?", True),
    ("Q2 subtotal", "What was Q1 revenue?", False),
])
def test_period_row_named_in_other_words(value, question, ok):
    assert periods.row_label_grounded(value, question) is ok


def test_inside_a_range_only_when_the_whole_range_is_listed():
    question = "average revenue April to June 2025"
    assert periods.row_label_grounded("May", question, ("Apr", "May", "Jun"))
    assert not periods.row_label_grounded("May", question, ("May",))


@pytest.mark.parametrize("months,question,incomplete", [
    (["Apr", "May", "Jun"], "average from April to June", False),
    (["Apr", "Jun"], "average from April to June", True),
    (["Apr", "May", "Jun", "Jul"], "average from April to June", True),
    (["Jul", "Aug", "Sep"], "total across July, August and September 2025", False),
    (["Jul", "Sep"], "total across July, August and September 2025", True),
    (["Apr", "May", "Jun", "Jul", "Aug", "Sep"], "from April 2024 to September 2024", False),
])
def test_month_list_must_be_the_months_asked(months, question, incomplete):
    assert periods.month_list_incomplete(months, question) is incomplete


@pytest.mark.parametrize("rec,value,years", [
    (record("Revenue-FY2025-26.xlsx", note="April to March"), "May", {"2025"}),
    (record("Revenue-FY2025-26.xlsx", note="April to March"), "Feb", {"2026"}),
    (record("Revenue-FY2024-25.xlsx"), "Jun", {"2024"}),  # the Q1 row under Apr-Jun shows the start
    (record("Revenue-FY2025-26.xlsx", note="July to June"), "Apr", set()),  # the file disagrees with itself
    (record("Revenue-FY2025-26.xlsx", months=("Jan", "Feb")), "Jan", set()),  # calendar not shown
    (record("Revenue.xlsx", note="April to March"), "May", set()),  # no fiscal year named
])
def test_calendar_year_only_where_the_file_shows_it(rec, value, years):
    assert periods.period_years(rec, rec["tables"][0], [value]) == years


def test_actual_and_budget_do_not_stand_in_for_each_other():
    actual, budget = record("Revenue-FY2025-26.xlsx"), record("Revenue-FY2025-26-Budget.xlsx")
    assert periods.scenario_conflicts("the budgeted revenue for June", actual, actual["tables"][0])
    assert periods.scenario_conflicts("actual revenue for June", budget, budget["tables"][0])
    assert not periods.scenario_conflicts("revenue for June", budget, budget["tables"][0])
    assert not periods.scenario_conflicts("did actual exceed the budget", actual, actual["tables"][0])


@pytest.mark.parametrize("columns,question", [
    (["Column A", "2025", "2026F"], "debt held in 2025 and the 2026 forecast"),
    (["Item", "Actual", "Budget"], "budgeted travel spend"),
])
def test_a_table_printing_the_asked_scenario_is_not_refused(columns, question):
    named = record("Farm-indicators-2019-2026.xlsx")
    table = {**named["tables"][0], "columns": [{"name": c} for c in columns]}
    assert not periods.scenario_conflicts(question, named, table)


def test_series_ignores_year_and_scenario():
    names = ("Revenue-FY2024-25.xlsx", "Revenue-FY2025-26.xlsx", "Revenue-FY2025-26-Budget.xlsx", "Expenses-FY2025-26.xlsx")
    assert [periods.series(record(n)) for n in names] == ["revenue", "revenue", "revenue", "expenses"]


def test_period_key_orders_figures_in_time():
    rec = record("Revenue-FY2025-26.xlsx", note="April to March")
    table = rec["tables"][0]
    assert periods.period_key(rec, table, ["Aug"]) == (2025, 8) < periods.period_key(rec, table, ["Feb"]) == (2026, 2)
    assert periods.period_key(rec, table, ["Aug", "Sep"]) is None


@pytest.mark.parametrize("kind,question,ok", [
    ("sum", "staff plus logistics spend", True),
    ("sum", "what was total revenue in June", False),  # "total" alone must not add two years together
    ("percent_change", "the percentage change from August to September", True),
    ("percent_change", "what percent of revenue was chai", False),
])
def test_new_combinations_need_the_questions_own_words(kind, question, ok):
    assert combine.words_support(kind, question) is ok


def test_a_written_document_named_is_not_answered_from_a_table():
    rec = record("Expenses-FY2025-26.xlsx")
    assert periods.other_document_named("Q2 costs in the board memo", rec, rec["tables"][0]) == "memo"
    assert not periods.other_document_named("Q2 costs in the workbook", rec, rec["tables"][0])


def test_calendar_year_needs_the_file_to_say_so():
    said = record("Branch-Sales-2025.xlsx", months=("January",), note="January to December")
    silent = record("Branch-Sales-2025.xlsx", months=("January",))
    assert periods.period_years(said, said["tables"][0], ["January"]) == {"2025"}
    assert periods.period_years(silent, silent["tables"][0], ["January"]) == set()
    assert periods.series(said) == periods.series(record("Branch-Sales-2024.xlsx")) == "branch sales"


def test_an_answer_citing_only_another_years_month_is_refused():
    rec = record("Payroll-FY2025-26.xlsx", months=("Jul", "Aug"), note="July to June")
    rows = rec["tables"][0]["rows"]
    rows[0]["passages"], rows[1]["passages"] = ["c-jul"], ["c-aug"]
    rec["tables"][1]["rows"][0]["passages"] = ["c-note"]
    records = {"v": rec}
    assert periods.cited_period_conflict("salaries in August 2024?", records, {"c-aug"})
    assert not periods.cited_period_conflict("salaries in August 2025?", records, {"c-aug"})
    assert not periods.cited_period_conflict("salaries in August?", records, {"c-aug"})
    assert not periods.cited_period_conflict("August 2024 compared with August 2025?", records, {"c-aug"})


# -- defects found by the read-only review -----------------------------------------------------------------------------

@pytest.mark.parametrize("question,ok", [
    ("percentage change from August to September", True),
    ("percentage change in total between April and May", True),
    ("by what percentage is April higher than May?", False),
    ("percentage change against May", False),
])
def test_percentage_change_needs_a_stated_direction(question, ok):
    assert combine.words_support("percent_change", question) is ok


def test_two_named_months_are_not_a_half_year():
    assert not periods.row_label_grounded("TOTAL (Apr-Sep)", "total for April and September?")


def test_years_amounts_and_other_year_wording():
    assert periods.asked_years("April invoices over 2000") == set()
    assert periods.asked_years("April 2025 invoices") == {"2025"}
    assert periods.year_wording("August revenue in fiscal year 2025-26") and periods.year_wording("revenue last year")


def test_each_month_keeps_its_own_year():
    rec = record("Revenue-FY2025-26.xlsx", note="April to March")
    table = rec["tables"][0]
    assert periods.pair_conflict("January 2026 and April 2025", rec, table, ["Jan", "Apr"]) == ""
    assert periods.pair_conflict("January 2025 and April 2026", rec, table, ["Jan", "Apr"])


def test_other_currencies_are_not_the_same_column():
    assert query._column_map(["Total (INR)"], ["Total (USD)", "Month"]) is None
    assert query._column_map(["Total (INR)"], ["Total (INR)", "Total (USD)"]) == {"Total (INR)": "Total (INR)"}
    assert query._column_map(["Total (INR)"], ["Total"]) == {"Total (INR)": "Total"}


def test_budget_versus_actual_file_is_neither():
    mixed = record("Budget-vs-Actual.xlsx")
    assert not periods.scenario_conflicts("actual marketing spend", mixed, mixed["tables"][0])


def test_new_combinations_are_not_offered_without_the_flag():
    assert "percent_change" not in str(plan_json_schema(2, combine=True))
    assert "percent_change" in str(plan_json_schema(2, combine=True, period_combines=True))
    assert "percent_change" not in TABLE_COMBINE_NOTE and "percent_change" in TABLE_PERIOD_COMBINE_NOTE
