"""P0-A: a multi-month period is read as ALL its months, through the real table path with a scripted planner (no model).

The fixture has the structure of the MT08 case (an invented council budget: a service column and twelve month columns whose
heading prints the financial-year span), and none of its figures."""
from tests.unit._plain import plain
import json
import pytest
from test_table_query import fx, _write  # noqa: F401
from docket.intelligence.query.classifier import QueryMode
from docket.intelligence.tables import period_scope as ps
from docket.intelligence.tables.plan import Aggregate, ColumnsSum, Filter

MONTHS = "Apr May Jun Jul Aug Sep Oct Nov Dec Jan Feb Mar".split()
SPAN = "Month (financial year 2024/25: April 2024 to March 2025) / "
PARKS = [101, 102, 103, 104, 105, 106, 107, 108, 109, 110, 111, 112]
LIBS = [10, 20, 30, 40, 50, 60, 70, 80, 90, 100, 110, 120]
FILE = "Council-Budget-2024-25.csv"
Q = f"What was the total cost for Parks and open spaces for the first half of the financial year in {FILE}?"


def write(fx, header_prefix=SPAN, months=MONTHS, name=FILE):
    head = ["Directorate / service", *[header_prefix + m for m in months]]
    _write(fx.env.folder / name, [head, ["Parks and open spaces", *PARKS[: len(months)]], ["Libraries", *LIBS[: len(months)]]])
    return fx.ingest()


class Planner:
    def __init__(self, plan, base):
        self.plan, self.calls, self.base = plan, [], base

    def generate(self, **kw):
        self.calls.append(kw)
        return json.dumps(self.plan)

    def embed(self, text):
        return self.base.embed(text)

    def embed_batch(self, texts):
        return self.base.embed_batch(texts)


def apr_only(prefix=SPAN):
    return {"operation": "sum", "table": "T1", "column": prefix + "Apr",
            "filters": [{"column": "Directorate / service", "op": "eq", "value": "Parks and open spaces"}]}


def ask(fx, question, plan, prefix=SPAN, **kw):
    fx.versions = write(fx, prefix, **kw)
    gw = Planner(plan, fx.gw)
    svc = fx.service(unified_engine_enabled=True, table_period_binding=True, planner_typed_schema=True)
    svc._gateway = gw
    return svc.ask(question, mode=QueryMode.FAST), gw


def test_first_half_of_the_financial_year_sums_april_to_september(fx):
    r, gw = ask(fx, Q, apr_only())
    assert not r.abstained and r.table_query["status"] == "answered"
    assert r.table_query["plan"]["operation"] == "columns_sum" and len(r.table_query["plan"]["columns"]) == 6
    assert str(sum(PARKS[:6])) in r.answer.replace(",", "") and "101 " not in r.answer.replace(",", "") + " "
    assert any(n.get("action") == "sum_set_to_stated_period" for n in r.table_query["normalized"])
    assert r.table_query["period_scope"]["months"] == [4, 5, 6, 7, 8, 9] and r.table_query["period_scope"]["fiscal_calendar"] is True
    assert len(gw.calls) == 1


def test_a_period_the_table_does_not_fully_cover_is_refused_not_summed_in_part(fx):
    r, _ = ask(fx, Q, apr_only(), months=MONTHS[:4])  # only Apr..Jul are in the table
    assert r.abstained or "401" not in plain(r.answer).replace(",", "")
    assert str(sum(PARKS[:4])) not in r.answer.replace(",", "") and str(sum(PARKS[:6])) not in r.answer.replace(",", "")
    assert "not fully covered" in r.answer or "no column" in r.answer or r.abstained


def test_the_fiscal_calendar_is_not_assumed_when_the_source_does_not_state_it(fx):
    # same twelve columns in the same order, but nothing prints a financial year: "first half of the financial year" cannot be placed
    r, _ = ask(fx, Q, apr_only("Month / "), prefix="Month / ")
    assert r.abstained or str(sum(PARKS[:6])) not in r.answer.replace(",", "")
    assert str(sum(PARKS[:6])) not in r.answer.replace(",", "")


def test_a_quarter_label_with_a_stated_fiscal_calendar_and_no_qualifier_is_asked_about(fx):
    r, _ = ask(fx, f"What was the total cost for Parks and open spaces in Q3 in {FILE}?", apr_only())
    assert r.abstained and "calendar or the financial year" in r.answer
    assert str(sum(PARKS[6:9])) not in r.answer.replace(",", "")


def test_a_fiscal_quarter_is_expanded_from_the_stated_year_start(fx):
    r, _ = ask(fx, f"What was the total cost for Parks and open spaces in the third quarter of the financial year in {FILE}?", apr_only())
    assert not r.abstained and str(sum(PARKS[6:9])) in r.answer.replace(",", "")
    assert r.table_query["period_scope"]["months"] == [10, 11, 12]


def test_an_explicit_month_range_is_summed_in_full(fx):
    r, _ = ask(fx, f"What was the total cost for Parks and open spaces from June to August in {FILE}?", apr_only())
    assert not r.abstained and str(sum(PARKS[2:5])) in r.answer.replace(",", "")


def test_a_correct_plan_is_left_alone(fx):
    fx.versions = write(fx)
    cols = [SPAN + m for m in MONTHS[:6]]
    plan = {"operation": "columns_sum", "table": "T1", "columns": cols,
            "filters": [{"column": "Directorate / service", "op": "eq", "value": "Parks and open spaces"}]}
    gw = Planner(plan, fx.gw)
    svc = fx.service(unified_engine_enabled=True, table_period_binding=True, planner_typed_schema=True)
    svc._gateway = gw
    r = svc.ask(Q, mode=QueryMode.FAST)
    assert not r.abstained and str(sum(PARKS[:6])) in r.answer.replace(",", "")
    assert not any(n.get("action") == "sum_set_to_stated_period" for n in (r.table_query.get("normalized") or []))


def test_a_plain_single_month_question_is_not_touched(fx):
    r, _ = ask(fx, f"What was the cost for Parks and open spaces in April in {FILE}?", apr_only())
    assert not r.abstained and "101" in r.answer
    assert "period_scope" not in r.table_query
