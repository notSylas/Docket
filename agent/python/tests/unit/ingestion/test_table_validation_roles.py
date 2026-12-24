"""Plan validation judges the numbers in a question by role (see `tables.question`), and the numerical execution
contract (`tables.contract`). Hand-built tables: no ingestion, no model."""

from __future__ import annotations

import pytest

from docket.intelligence.tables import contract
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.question import check_plan

POP = "Population Estimate (as of July 1) / "


def _table(columns, stem="sp500_constituents.csv", sheet=None):
    cols = [{"id": f"c{i}", "index": i, "name": n, "header_path": n.split(" / ")} for i, n in enumerate(columns)]
    return (
        {"identity": {"file_name": stem}},
        {"id": "T", "sheet": sheet, "columns": cols, "rows": []},
    )


CSV = _table(["Symbol", "Security", "GICS Sector", "Date added", "CIK"])
# Entity validation now requires an actual record, independently of plan labels.
CSV[1]["rows"] = [{"id": "company", "cells": [
    {"column_id": "c0", "value": "ABT"},
    {"column_id": "c1", "value": "Abbott Laboratories"},
]}]

BOOK = _table(["Geographic Area", "April 1, 2020 Estimates Base", POP + "2020", POP + "2023"], "census.xlsx")
BEA = _table(["Column 1", "2023 / Oct. / Percent change from preceding month"], "bea.pdf")
F = lambda column, value, op="eq": {"column": column, "op": op, "value": value}  # noqa: E731


def plan(operation, **rest):
    return parse_plan({"operation": operation, "table": "T", **rest})


def lookup(filters, columns):
    return plan("lookup", filters=filters, columns=columns)


def ok(question, proposed, fixture=CSV):
    check_plan(proposed, question, *fixture)


def refused(question, proposed, code="plan_mismatch", fixture=CSV):
    with pytest.raises(Refusal) as caught:
        check_plan(proposed, question, *fixture)
    assert caught.value.code == code, caught.value.message


# -- entity / dataset identifiers are not constraints ---------------------------------------------------------


@pytest.mark.parametrize("question", [
    "In the S&P 500 constituents file, what is the GICS sector of Abbott Laboratories?",  # '&'-name, file stem sp500
    "In the SP500 listing, what is the GICS sector of Abbott Laboratories?",
    "In the constituents file, what is the GICS sector of Abbott Laboratories among the 500 companies?",  # digits in stem
])
def test_dataset_identifiers_need_not_appear_in_the_plan(question):
    ok(question, lookup([F("Security", "Abbott Laboratories")], ["GICS Sector"]))


def test_a_company_name_with_digits_is_an_identifier():
    ok("On what date was 3M added to the index in the S&P 500 constituents file?",
       lookup([F("Security", "3M")], ["Date added"]))


def test_a_plain_quantity_is_still_a_constraint():
    refused("How many companies have a CIK of 12345?", plan("count", filters=[]))
    ok("How many companies have a CIK of 12345?", plan("count", filters=[F("CIK", "12345")]))


# -- document / table identifiers ------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "In table 5, what is the GICS sector of Abbott Laboratories?",
    "On page 3, what is the GICS sector of Abbott Laboratories?",
    "Per RFC 3986, what is the GICS sector of Abbott Laboratories?",
    "In section 8, what is the GICS sector of Abbott Laboratories?",
])
def test_numbers_that_name_a_document_part_are_not_constraints(question):
    ok(question, lookup([F("Security", "Abbott Laboratories")], ["GICS Sector"]))


# -- temporal constraints must be carried by the plan ------------------------------------------------------------


def test_a_period_in_a_chosen_column_heading_is_satisfied():
    ok("What was the July 1, 2023 population estimate for Texas?",
       lookup([F("Geographic Area", "Texas")], [POP + "2023"]), BOOK)


def test_a_period_the_plan_does_not_use_is_refused():
    refused("What was the July 1, 2023 population estimate for Texas?",
            lookup([F("Geographic Area", "Texas")], [POP + "2020"]), fixture=BOOK)
    refused("What was the estimate for Texas in 2031?", lookup([F("Geographic Area", "Texas")], [POP + "2023"]),
            fixture=BOOK)


def test_a_day_of_the_month_needs_its_month_in_the_headings_or_a_filter():
    refused("What was the March 1, 2023 estimate for Texas?",
            lookup([F("Geographic Area", "Texas")], [POP + "2023"]), fixture=BOOK)


def test_a_period_in_a_filter_value_is_satisfied():
    ok("How many companies were added on 1957-03-04?", plan("count", filters=[F("Date added", "1957-03-04")]))


# -- thresholds ------------------------------------------------------------------------------------------------------


def test_a_threshold_must_be_a_filter_with_the_matching_operator():
    question = "How many companies in the S&P 500 constituents file have a CIK of more than 500?"
    refused(question, plan("count", filters=[]))
    refused(question, plan("count", filters=[F("CIK", "500", "lt")]))
    ok(question, plan("count", filters=[F("CIK", "500", "gt")]))


def test_a_year_after_a_comparator_is_a_threshold():
    refused("How many companies were added after 2000?", plan("count", filters=[]))
    ok("How many companies were added after 2000?", plan("count", filters=[F("Date added", "2000", "gt")]))


# -- result limits -----------------------------------------------------------------------------------------------------


@pytest.mark.parametrize("question", [
    "Which are the top 5 companies by CIK?", "List the first 3 companies in the file.",
    "What are the 10 largest CIK values?",
])
def test_a_result_limit_is_unsupported(question):
    refused(question, plan("count", filters=[]), "unsupported")


def test_first_3_months_is_not_a_result_limit():
    # a duration is a quantity, not a limit; it is still a constraint the plan must carry
    refused("How many companies were added in the first 3 months?", plan("count", filters=[]))


# -- invented filter values and Parent / Label -------------------------------------------------------------------


def test_an_invented_filter_value_is_still_refused():
    refused("What is the GICS sector of Spotify in the S&P 500 constituents file?",
            lookup([F("Security", "SPOT")], ["GICS Sector"]), code="entity_unresolved")


def test_a_parent_label_value_is_grounded_when_each_part_is():
    q = ("What was the percent change from the preceding month in disposable personal income, "
         "chained (2017) dollars, for October 2023?")
    ok(q, lookup([F("Column 1", "Disposable personal income: / Chained (2017) dollars")],
                 ["2023 / Oct. / Percent change from preceding month"]), BEA)
    refused(q, lookup([F("Column 1", "Price indexes: / Chained (2017) dollars")],
                      ["2023 / Oct. / Percent change from preceding month"]), fixture=BEA)


def test_a_label_with_a_word_between_is_grounded_and_its_own_excluding_is_not_a_negation():
    q = ("What was the percent change from the preceding month in the PCE price index excluding food and energy "
         "for October 2023?")
    ok(q, lookup([F("Column 1", "PCE, excluding food and energy")],
                 ["2023 / Oct. / Percent change from preceding month"]), BEA)


def test_a_real_exclusion_is_still_refused():
    refused("List the Security for companies excluding Information Technology.",
            plan("filter", filters=[F("GICS Sector", "Information Technology")], columns=["Security"]))


# -- percent change and unsupported calculations ----------------------------------------------------------------------


def test_a_stored_percent_change_column_is_a_lookup_not_a_calculation():
    ok("What was the percent change from the preceding month in PCE for October 2023?",
       lookup([F("Column 1", "PCE")], ["2023 / Oct. / Percent change from preceding month"]), BEA)


@pytest.mark.parametrize("question", [
    "Calculate the percent change from the preceding month in PCE for October 2023.",
    "What is the percent change between October 2023 and November 2023 for PCE?",
])
def test_asking_to_compute_a_percent_change_is_unsupported(question):
    refused(question, lookup([F("Column 1", "PCE")], ["2023 / Oct. / Percent change from preceding month"]),
            "unsupported", BEA)


def test_a_percent_change_with_no_stored_column_is_unsupported():
    refused("What is the percent change in CIK for Abbott Laboratories?",
            lookup([F("Security", "Abbott Laboratories")], ["CIK"]), "unsupported")


@pytest.mark.parametrize("question", [
    "What is the median CIK?", "What is the ratio of Information Technology to Health Care companies?",
    "What is the percentage of total companies in Health Care?",
])
def test_unsupported_calculations_still_refuse(question):
    refused(question, plan("average", column="CIK"), "unsupported")


# -- the contract --------------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("code", "cls"), [
    ("unsupported", contract.UNRESOLVED_INTENT), ("invalid_plan", contract.INVALID_PLAN),
    ("plan_mismatch", contract.INVALID_PLAN), ("unknown_table", contract.INVALID_PLAN),
    ("ambiguous_row", contract.AMBIGUOUS_DATA), ("ambiguous_table", contract.AMBIGUOUS_DATA),
    ("no_matching_row", contract.NO_MATCHING_RECORD), ("unverified_data", contract.DAMAGED_SOURCE),
    ("incomplete_data", contract.DAMAGED_SOURCE),
])
def test_refusal_codes_map_to_contract_classes(code, cls):
    assert contract.classify(code) == cls


def test_numeric_requests_are_told_from_the_plan_the_column_or_the_words():
    assert contract.numeric_request("anything", plan("count", filters=[]), None)
    numbers = {"columns": [{"id": "c0", "name": "CIK", "header_path": ["CIK"]},
                           {"id": "c1", "name": "GICS Sector", "header_path": ["GICS Sector"]}],
               "rows": [{"cells": [{"column_id": "c0", "value": "12"}, {"column_id": "c1", "value": "Health Care"}]}]}
    assert contract.numeric_request("q", lookup([F("GICS Sector", "Health Care")], ["CIK"]), numbers)
    assert not contract.numeric_request("q", lookup([F("CIK", "12")], ["GICS Sector"]), numbers)
    assert contract.numeric_request("How many companies are in Health Care?", None, None)
    assert not contract.numeric_request("What does section 8 say after 30 days?", None, None)


def test_only_a_failed_numeric_request_stays_structured():
    refusal = Refusal("plan_mismatch", "x")
    assert contract.stays_structured(refusal, "How many?", plan("count", filters=[]), None)
    assert not contract.stays_structured(refusal, "What does section 8 say after 30 days?", None, None)
    assert not contract.stays_structured(Refusal("ambiguous_row", "x"), "How many?", None, None)  # already terminal


def test_the_limitation_text_is_plain_and_gives_no_figure():
    text = contract.render(contract.INVALID_PLAN, Refusal("plan_mismatch", "the filter 'X' is not in the question"), "a.csv")
    assert text.startswith("The table calculation in a.csv could not be completed") and "No figure is given." in text


# -- a guessed answer in a filter on a requested column is normalized away -------------------------------------

from docket.intelligence.tables.query import TableQuery  # noqa: E402
from docket.intelligence.tables.question import normalize_plan  # noqa: E402

NOV = "2023 / Nov. / Percent change from preceding month"
BEA2 = _table(["Column 1", NOV, "2023 / Oct. / Percent change from preceding month"], "bea.pdf")
Q_PCE = ("In the summary table of the BEA release, what was the percent change from the preceding month "
         "in the PCE price index for November 2023?")


def _guessed(question=Q_PCE):
    return lookup([F("Column 1", "Price indexes: / PCE"), F(NOV, "0.4")], [NOV])


def test_a_filter_on_a_requested_column_with_an_ungrounded_value_is_dropped_and_recorded():
    fixed, notes = normalize_plan(_guessed(), Q_PCE)
    assert [f.column for f in fixed.filters] == ["Column 1"] and fixed.columns == [NOV]
    assert notes == [{"action": "dropped_filter_on_output_column", "column": NOV, "op": "eq", "value": "0.4",
                      "reason": "the value is not in the question and its column is requested"}]
    ok(Q_PCE, fixed, BEA2)                      # what remains still passes the unchanged grounding check


def test_a_grounded_filter_on_a_requested_column_is_kept():
    question = "Which GICS Sector has the company where GICS Sector is Health Care and what is the Security?"
    proposed = lookup([F("GICS Sector", "Health Care"), F("Security", "Abbott")], ["GICS Sector"])
    fixed, notes = normalize_plan(proposed, "Which Security, where GICS Sector is Health Care, is Abbott?")
    assert notes == [] and fixed is proposed


def test_an_invented_value_on_another_column_is_not_normalized_and_is_still_refused():
    question = "What is the GICS sector of Abbott Laboratories?"
    proposed = lookup([F("Security", "Abbott Laboratories"), F("Symbol", "SPOT")], ["GICS Sector"])
    fixed, notes = normalize_plan(proposed, question)
    assert notes == [] and fixed is proposed
    refused(question, proposed, code="entity_mismatch")


def test_a_real_constraint_spelled_differently_is_never_dropped():
    # "more than five" is a genuine threshold the planner wrote as 5: the value is not in the question text, but the
    # question states a comparator and a spelled-out amount, so nothing is dropped and the plan is judged as before
    question = "What is the Security whose CIK is more than five hundred thousand?"
    proposed = lookup([F("CIK", "500000", "gt")], ["CIK"])
    fixed, notes = normalize_plan(proposed, question)
    assert notes == [] and fixed is proposed
    proposed = lookup([F("CIK", "3")], ["CIK"])
    assert normalize_plan(proposed, "What is the Security whose CIK is three?") == (proposed, [])


def test_only_equality_filters_of_a_single_row_lookup_are_dropped():
    many = plan("filter", columns=["CIK"], filters=[F("CIK", "999")])
    assert normalize_plan(many, "Show the CIK values") == (many, [])
    ranged = lookup([F("CIK", "999", "gt"), F("Security", "Abbott")], ["CIK"])
    assert normalize_plan(ranged, "Show the CIK of Abbott") == (ranged, [])


def test_only_lookup_and_filter_plans_are_normalized():
    aggregate = plan("sum", column="CIK", filters=[F("CIK", "999")])
    assert normalize_plan(aggregate, "What is the sum of the CIK?") == (aggregate, [])


def test_if_every_filter_was_a_guess_nothing_is_left_to_pick_a_row_by():
    only = lookup([F(NOV, "0.4")], [NOV])
    fixed, notes = normalize_plan(only, Q_PCE)
    assert fixed.filters == [] and len(notes) == 1


class _Engine:
    def __init__(self, fixture):
        self.record, self.table = fixture[0], fixture[1]
        self.record = {**self.record, "tables": [{**self.table, "id": "T"}]}
        self.executed = None

    def records(self, allowed):
        return {"v1": self.record}

    def execute(self, plan, allowed, records=None, question=""):
        self.executed = plan
        raise Refusal("no_matching_row", "no row has the requested values")


class _Gateway:
    def __init__(self, raw):
        self.raw = raw

    def generate(self, **_):
        return self.raw


def _run(proposed, question):
    import json
    engine = _Engine(BEA2)
    tq = TableQuery(engine, _Gateway(json.dumps({**proposed.model_dump(), "table": "T1"})), numeric_contract=True)
    return tq.run(question, ["v1"], [], named_version_ids=["v1"]), engine


def test_the_planner_guess_no_longer_ends_in_a_false_refusal_and_is_recorded():
    outcome, engine = _run(_guessed(), Q_PCE)
    assert engine.executed is not None and [f.column for f in engine.executed.filters] == ["Column 1"]
    assert outcome.record["normalized"][0]["value"] == "0.4"
    assert outcome.record["refusal"]["code"] != "plan_mismatch"      # it reached execution


def test_an_invented_filter_on_another_column_is_still_refused_by_the_query_path():
    proposed = lookup([F("Column 1", "SPOT"), F(NOV, "0.4")], [NOV])
    outcome, engine = _run(proposed, Q_PCE)
    assert engine.executed is None and outcome.record["refusal"]["code"] == "plan_mismatch"


def test_a_plan_whose_only_filter_is_a_guess_is_refused_as_before():
    outcome, engine = _run(lookup([F(NOV, "0.4")], [NOV]), Q_PCE)
    assert engine.executed is None and outcome.record["refusal"]["code"] == "plan_mismatch"
    assert outcome.record["normalized"]
