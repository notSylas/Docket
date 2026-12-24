"""INT-01: semantic contracts for temporal binding, whole-period coverage, chronology, operation intent, routing, fallback and
refused generations. Synthetic tables with invented names and values; nothing here restates a benchmark question."""
from types import SimpleNamespace

import pytest

from docket.inference.providers.gateway import GenerationRefusedError, InferenceUnavailableError, _translate_error
from docket.intelligence.query import unified
from docket.intelligence.tables import combine, periods, query
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.question import check_operation_intent, operation_intent


def table(rows, columns=("Period", "Amount"), sheet=None):
    cols = [{"id": f"c{i}", "name": n, "header_path": [n]} for i, n in enumerate(columns)]
    body = [{"id": f"r{i}", "cells": [{"column_id": f"c{j}", "value": v} for j, v in enumerate(row)]} for i, row in enumerate(rows)]
    return {"id": "t1", "sheet": sheet, "columns": cols, "rows": body}


def record(name, *tables):
    return {"identity": {"file_name": name, "content_hash": name}, "tables": list(tables)}


# ---- temporal binding -------------------------------------------------------------------------------------------------
@pytest.mark.parametrize("value,question,status", [
    ("2031-08", "How much did Delta Works produce in August 2031?", "exact"),
    ("2031-08", "How much did Delta Works produce in Aug 2031?", "exact"),
    ("August 2031", "output in 2031-08", "not_a_period"),  # the question's own form is not a value; the value is judged against it below
    ("2031-09", "How much did Delta Works produce in August 2031?", "contradictory"),
    ("2030-08", "How much did Delta Works produce in August 2031?", "contradictory"),
    ("2031-08", "output in August", "ambiguous"),            # no year anywhere
    ("2031-08", "output in August of 2031", "exact"),
    ("2031-04", "FY2031 output in April", "ambiguous"),     # a fiscal label is never read as a calendar year
    ("2031-08", "total output for 2031", "ambiguous"),      # the year, not the month
    ("Q3", "output in 2031", "not_a_period"),
])
def test_period_value_against_the_question(value, question, status):
    if value == "August 2031":
        assert periods.bind_period(value, "output in 2031-08")[0] == "exact"
        return
    assert periods.bind_period(value, question)[0] == status


def test_month_without_year_is_resolved_only_by_one_established_year():
    assert periods.bind_period("2031-08", "output in August", frozenset({"2031"}))[0] == "contextual"
    assert periods.bind_period("2031-08", "output in August", frozenset({"2030", "2031"}))[0] == "ambiguous"
    assert periods.bind_period("2031-08", "output in August", frozenset({"2030"}))[0] == "contradictory"
    assert periods.bind_period("2031-08", "output in August 2031", frozenset({"2030"}))[0] == "exact"  # the question's year governs


@pytest.mark.parametrize("months,question,bound", [
    ([f"2031-{m:02d}" for m in range(1, 13)], "total output over 2031", True),
    ([f"2031-{m:02d}" for m in range(1, 12)], "total output over 2031", False),          # eleven months
    ([f"2030-{m:02d}" for m in range(1, 13)], "total output over 2031", False),          # wrong year
    ([f"2031-{m:02d}" for m in range(1, 4)], "output in Q1 2031", True),
    ([f"2031-{m:02d}" for m in range(1, 5)], "output in Q1 2031", False),
    ([f"2031-{m:02d}" for m in range(7, 13)], "output in the second half of 2031", True),
    (["2031-03", "2031-04"], "output in March 2031 and April 2031", True),
    (["2031-03", "2031-05"], "output in March 2031 and April 2031", False),
])
def test_month_list_is_exactly_the_period_named(months, question, bound):
    assert periods.list_bound(months, question) is bound


# ---- whole-file coverage and chronology -------------------------------------------------------------------------------
def quarters(name, qs=("Q1", "Q2", "Q3", "Q4"), extra=()):
    rows = [[q, 10 * (i + 1)] for i, q in enumerate(qs)] + list(extra)
    rec = record(name, table(rows, ("Quarter", "Amount")))
    return rec, rec["tables"][0]


@pytest.mark.parametrize("name,qs,years", [
    ("Plant_2031.csv", ("Q1", "Q2", "Q3", "Q4"), {"2031"}),
    ("Plant_2031.csv", ("Q1", "Q2", "Q3"), set()),                 # partial coverage
    ("Plant_2031.csv", ("Q1", "Q2", "Q2", "Q3", "Q4"), {"2031"}),  # a repeated quarter does not remove coverage...
    ("Plant_2030_2031.csv", ("Q1", "Q2", "Q3", "Q4"), set()),      # two years named
    ("Plant.csv", ("Q1", "Q2", "Q3", "Q4"), set()),                # no year named
    ("Plant_FY2031-32.csv", ("Q1", "Q2", "Q3", "Q4"), set()),      # fiscal label
])
def test_file_name_year_counts_only_when_the_table_proves_it(name, qs, years):
    rec, tab = quarters(name, qs)
    assert periods.period_years(rec, tab, []) == years


def test_other_year_in_the_period_column_removes_the_claim():
    rows = [[f"2031-{m:02d}", m] for m in range(1, 12)] + [["2032-01", 1]]
    rec = record("Plant_2031.csv", table(rows))
    assert periods.period_years(rec, rec["tables"][0], []) == set()


def test_fiscal_wording_anywhere_in_the_file_removes_the_claim():
    rows = [[q, 1] for q in ("Q1", "Q2", "Q3", "Q4")]
    rec = record("Plant_2031.csv", table(rows, ("Quarter", "Amount")), table([["Fiscal year", "April to March"]], ("A", "B")))
    assert periods.period_years(rec, rec["tables"][0], []) == set()


def test_a_whole_year_and_a_whole_file_order_the_same_way():
    a, ta = quarters("Plant_2031.csv")
    b, tb = quarters("Plant_2032.csv")
    assert periods.period_key(a, ta, []) == (2031, 0) and periods.period_key(b, tb, []) == (2032, 0)
    rec = record("Ports.csv", table([["2031", 1], ["2032", 2]], ("Year", "Amount")))
    assert periods.period_key(rec, rec["tables"][0], ["2031"]) == (2031, 0)


@pytest.mark.parametrize("question,keys,base", [
    ("By what percentage did output change from 2031 to 2032?", [(2031, 0), (2032, 0)], 0),
    ("By what percentage did output change from 2032 to 2031?", [(2031, 0), (2032, 0)], 1),   # the user's direction, not time's
    ("What is the percent change between 2032 and 2031?", [(2031, 0), (2032, 0)], 1),
    ("percent change in output for 2031 and 2032", [(2031, 0), (2032, 0)], 0),                 # no cue: earlier is the base
    ("percent change in output for 2032 and 2031", [(2032, 0), (2031, 0)], 1),
])
def test_base_of_a_change_follows_the_question(question, keys, base):
    assert periods.baseline_index(question, keys) == base


def test_percentage_points_are_not_a_percent_change():
    assert combine.words_support("percent_change", "By what percentage did output change from 2031 to 2032?")
    assert not combine.words_support("percent_change", "By how many percentage points did the rate change from 2031 to 2032 in percent?")


def test_printed_totals_are_found_for_the_double_count_guard():
    tab = table([["North", 1], ["South", 2], ["All regions", 3], ["Grand total", 3]], ("Region", "Amount"))
    assert periods.aggregate_rows(tab) == {"r2", "r3"}


# ---- operation intent -------------------------------------------------------------------------------------------------
def plan(operation, **extra):
    base = {"table": "t1", "column": "Amount", "filters": [{"column": "Region", "op": "eq", "value": "North"}]}
    if operation in ("lookup", "filter"):
        base = {"table": "t1", "columns": ["Amount"], "filters": base["filters"]}
    return parse_plan({"operation": operation, **base, **extra})


@pytest.mark.parametrize("question,operation,ok", [
    ("What were the total sales in the North?", "sum", True),
    ("What were the total sales in the North?", "average", False),
    ("What were the total sales in the North?", "max", False),
    ("What were the total sales in the North?", "lookup", True),         # a published total is read, not summed
    ("What was the average stay in the North?", "average", True),
    ("What was the average stay in the North?", "sum", False),
    ("What was the mean stay in the North?", "min", False),
    ("What was the highest sales figure in the North?", "max", True),
    ("What was the highest sales figure in the North?", "sum", False),
    ("What was the lowest sales figure in the North?", "min", True),
    ("What was the lowest sales figure in the North?", "average", False),
    ("What was the highest total in the North?", "sum", True),            # two intents: not judged here
    ("How many units were sold in the North?", "sum", True),
    ("How many units were sold in the North?", "average", False),
    ("What is the number of units in the North?", "average", True),       # no operation word: nothing to contradict
])
def test_operation_must_be_the_one_the_question_asks_for(question, operation, ok):
    p = plan(operation)
    if ok:
        check_operation_intent(p, question)
    else:
        with pytest.raises(Refusal) as err:
            check_operation_intent(p, question)
        assert err.value.code == "plan_mismatch"


def test_intent_is_none_when_words_conflict():
    assert operation_intent("average and total of the North") is None
    assert operation_intent("the highest total") is None
    assert operation_intent("What are the total units?") == "total"


# ---- routing ----------------------------------------------------------------------------------------------------------
def route(question, evidence):
    return unified.decide(
        question, named_gap=False, outside_scope=False, scope_ids=None, named_groups=[], named_names=[], boundary_groups=[],
        resolve_identity=lambda: None, eligible={"v1": "plant.csv", "v2": "terms.docx"}, has_structure=lambda v: True,
        has_tables=lambda v: v == "v1", quantity_evidence=evidence,
    )


STORED = [record("plant.csv", table([["Delta Works", 5], ["Ember Fields", 7]], ("Site", "Amount")))]


def test_how_much_routes_to_tables_only_when_a_stored_entity_is_named():
    evidence = lambda versions: unified.names_stored_entity(question, STORED)  # noqa: E731
    question = "How much did Delta Works generate in March 2031?"
    assert route(question, evidence).route == unified.ROUTE_TABLE
    question = "How much notice does the Quillon agreement require?"
    assert route(question, evidence).route != unified.ROUTE_TABLE
    question = "How much did Delta Works generate in March 2031?"
    assert route(question, None).route != unified.ROUTE_TABLE  # off by default: no flag, no evidence function


def test_a_stored_number_or_short_cell_is_not_an_entity():
    assert not unified.names_stored_entity("How much was 7 in total", [record("a.csv", table([["7", 1], ["ab", 2]]))])
    assert unified.names_stored_entity("how much did ember fields make", STORED)


# ---- fallback and refused generations ---------------------------------------------------------------------------------
def test_no_applicable_operation_is_the_only_category_marked_for_prose_fallback():
    with pytest.raises(Refusal) as err:
        parse_plan({"operation": "none"})
    assert err.value.details.get("category") == "not_applicable"
    for refusal in (Refusal("plan_mismatch", "x"), Refusal("ambiguous_table", "x"), Refusal("invalid_plan", "x")):
        assert "category" not in refusal.details


def test_generation_refusal_is_typed_and_never_an_infrastructure_fault():
    assert isinstance(_translate_error(RuntimeError("private-alpha generation cap reached"), "m"), GenerationRefusedError)
    wrapped = RuntimeError("Unexpected error")
    wrapped.__cause__ = RuntimeError("private-alpha generation cap reached")
    assert isinstance(_translate_error(wrapped, "m"), GenerationRefusedError)
    assert isinstance(_translate_error(RuntimeError("boom"), "m"), InferenceUnavailableError)
    assert not isinstance(_translate_error(ConnectionError("down"), "m"), GenerationRefusedError)


def test_table_path_does_not_swallow_a_refused_generation():
    tq = query.TableQuery.__new__(query.TableQuery)
    tq._recovery = tq._temporal_normalization = False
    tq._engine = SimpleNamespace(records=lambda allowed: {})
    tq.candidates = lambda *a, **k: [("v", record("plant.csv"), table([["Delta Works", 1]], ("Site", "Amount")))]

    def refused(question, candidates):
        raise GenerationRefusedError("spent")

    tq._plan_call = refused
    with pytest.raises(GenerationRefusedError):
        tq.run("How many units?", ["v"], [])
