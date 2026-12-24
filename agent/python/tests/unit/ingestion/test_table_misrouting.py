"""Wrong routing is not a failed calculation: a prose question the table path was offered by chance returns to ordinary
retrieval; a real calculation that did not compute stays a limitation (see `docket.intelligence.tables.contract`)."""

from __future__ import annotations

import json

import pytest

from docket.intelligence.tables import contract
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.query import TableQuery


def _table(columns, rows, tid="st_1"):
    cols = [{"id": f"c{i}", "name": n, "header_path": [], "index": i} for i, n in enumerate(columns)]
    return {
        "id": tid, "sheet": None, "header_basis": "parser_column_header", "columns": cols,
        "rows": [
            {"id": f"r{j}", "passages": [f"p{tid}{j}"], "coverage": 1.0, "locator": {}, "context": None,
             "cells": [{"column_id": f"c{i}", "value": str(v), "value_type": "text", "locator": {}}
                       for i, v in enumerate(row)]}
            for j, row in enumerate(rows)
        ],
    }


INTERVIEWS = _table(["Factors", "Number of interviews"], [["Roles were not clear to staff", "13"], ["Input was late", "12"]])


def _record(kind, name, tables):
    return {"kind": kind, "identity": {"file_name": name, "content_hash": "h"}, "tables": tables}


class FakeEngine:
    def __init__(self, record):
        self._record = record
        self.executed = []

    def records(self, allowed):
        return {"v1": self._record}

    def execute(self, plan, allowed, records=None, question=""):
        self.executed.append(plan)
        raise AssertionError("not reached in these tests")


class Planner:
    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def generate(self, *, system, prompt, **opts):
        self.calls += 1
        return json.dumps(self.reply)


def _run(question, reply, *, kind="document", name="report.pdf", table=INTERVIEWS, contract_on=True):
    engine = FakeEngine(_record(kind, name, [table]))
    query = TableQuery(engine, Planner(reply), numeric_contract=contract_on)
    return query.run(question, ["v1"], [f"p{table['id']}0"], [])


PROSE_COUNT = "For fiscal year 2022, how many of the agency's performance indicators had no target set?"


@pytest.mark.parametrize("reply", [
    {"operation": "none"},  # no supported operation
    {"operation": "count", "table": "T1", "filters": [{"column": "Indicator", "op": "eq", "value": "target"}]},  # unknown_column
    {"operation": "sum", "table": "T9", "column": "Number of interviews"},  # unknown table
])
def test_a_prose_question_wrongly_routed_to_an_unrelated_pdf_table_returns_to_text(reply):
    out = _run(PROSE_COUNT, reply)
    assert out.status == "fallback" and out.answer is None
    assert out.record["contract"]["class"] == "prose_fact" and out.record["contract"]["misrouted"] is True


def test_the_same_question_stays_a_limitation_when_the_contract_is_off_it_is_just_the_old_fallback():
    out = _run(PROSE_COUNT, {"operation": "none"}, contract_on=False)
    assert out.status == "fallback" and "misrouted" not in out.record["contract"]


@pytest.mark.parametrize(("question", "reply", "cls"), [
    ("What is the total Number of interviews?", {"operation": "none"}, "unresolved_intent"),  # names a heading
    ("What is the sum of the interviews for factors?", {"operation": "none"}, "unresolved_intent"),
    ("What is the total in table 3?", {"operation": "none"}, "unresolved_intent"),  # names a table
    ("How many staff said the roles were not clear to staff, in total?", {"operation": "none"}, "unresolved_intent"),  # a row label
    ("What is the median Number of interviews?",
     {"operation": "average", "table": "T1", "column": "Number of interviews"}, "unresolved_intent"),
    ("What is the total Number of interviews for Input was late?",
     {"operation": "sum", "table": "T1", "column": "Number of interviews",
      "filters": [{"column": "Factors", "op": "eq", "value": "Input was early"}]}, "invalid_plan"),  # invented value
])
def test_a_calculation_over_an_engaged_table_that_did_not_compute_stays_terminal(question, reply, cls):
    out = _run(question, reply)
    assert out.status == "limitation" and out.record["contract"]["class"] == cls
    assert out.record["contract"]["final"] is True and "No figure is given." in out.answer
    assert "misrouted" not in out.record["contract"]


@pytest.mark.parametrize("kind", ["csv", "workbook"])
def test_a_spreadsheet_is_never_treated_as_misrouted(kind):
    out = _run(PROSE_COUNT, {"operation": "none"}, kind=kind, name="data.csv" if kind == "csv" else "data.xlsx")
    assert out.status == "limitation" and out.record["contract"]["class"] == "unresolved_intent"


def test_a_mixed_offer_with_a_spreadsheet_stays_terminal():
    sheet = _table(["Team", "Score"], [["a", "1"]], tid="st_2")
    pdf, xlsx = _record("document", "r.pdf", [INTERVIEWS]), _record("workbook", "s.xlsx", [sheet])

    class Both(FakeEngine):
        def records(self, allowed):
            return {"v1": pdf, "v2": xlsx}

    out = TableQuery(Both(pdf), Planner({"operation": "none"}), numeric_contract=True).run(
        PROSE_COUNT, ["v1", "v2"], ["pst_10", "pst_20"], [])
    assert out.status == "limitation"


def test_a_sentence_taken_for_a_heading_does_not_engage_on_one_shared_word():
    prose_table = _table(["Column 1", "bureau has not set a target and, therefore, does not know what progress looks like."],
                         [["x", "y"]])
    out = _run(PROSE_COUNT, {"operation": "none"}, table=prose_table)
    assert out.status == "fallback" and out.record["contract"]["misrouted"] is True


@pytest.mark.parametrize("code", ["incomplete_data", "ambiguous_row", "ambiguous_table", "unverified_data",
                                  "missing_values", "summary_rows", "no_matching_row", "unsupported_filter",
                                  "incompatible_units"])
def test_integrity_and_data_refusals_are_never_misrouting(code):
    table = _table(["Factors", "Number of interviews"], [["a", "1"]])
    offered = [("v1", _record("document", "r.pdf", [table]), table)]
    assert not contract.misrouted(Refusal(code, "x"), PROSE_COUNT, offered)
    assert contract.misrouted(Refusal("unsupported", "x"), PROSE_COUNT, offered)
