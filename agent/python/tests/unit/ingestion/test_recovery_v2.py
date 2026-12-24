"""Integrated table recovery (flags `table_recovery`, `table_combine`): correct plans the checks refused for a wrong reason,
a line bound to its section, a difference expressed as a share of one operand, several single-table parts combined by code,
wider candidate tables. Every acceptance has a refusing counterpart. Real engine over scratch CSVs, canned planner, no model."""

from __future__ import annotations

from tests.unit._plain import plain

import csv
import json
import re
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.models import EvidenceVersion, VersionStatus
from docket.intelligence.query import unified
from docket.intelligence.tables.derive import percent_base
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.query import TableQuery
from docket.intelligence.tables.question import _month_in_question, check_plan, merge_parent_filters

DEFICIT = [["Item", "Amount (in millions of dollars)"], ["Deficit", "1832816"], ["Receipts", "4918000"]]
CREDIT = [["Item", "Amount (in billions of dollars)"], ["Consumer credit", "4947.2"], ["Revolving", "1300"]]
PLAIN = [["Item", "Amount"], ["Consumer credit", "4947.2"]]
NASA = [["Year", "Jan", "Feb"], ["2015", "1.0", "1.1"], ["2016", "1.18", "1.3"]]
NOAA = [["Date", "Departure"], ["201512", "0.9"], ["201601", "1.16"], ["201602", "1.2"]]
NSF = [["Year", "Doctorate recipients"], ["2012.0", "50943"], ["2022.0", "57596"]]
GRADE = [["Grade", "Step 1", "Step 10"], ["12", "75000", "97000"], ["13", "90025", "117034"]]
FORECAST = [["Item", "2025", "2026F"], ["Banks", "116.2", "NA"]]


class Planner:
    """Answers with a reply chosen from the prompt: `reply(files)` gets {file name: its T label}."""

    def __init__(self, reply):
        self.reply = reply
        self.calls = 0
        self.system = ""

    def generate(self, *, system="", prompt="", **_):
        self.calls += 1
        self.system = system
        labels = {m.group(2): m.group(1) for m in re.finditer(r'(T\d+): file "([^"]+)"', prompt)}
        return json.dumps(self.reply(labels) if callable(self.reply) else self.reply)


@pytest.fixture()
def lib(env: SimpleNamespace, monkeypatch):
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    for name, rows in {"deficit.csv": DEFICIT, "credit.csv": CREDIT, "plain.csv": PLAIN, "nasa.csv": NASA, "noaa.csv": NOAA,
                       "nsf.csv": NSF, "grade.csv": GRADE, "forecast.csv": FORECAST}.items():
        with open(env.folder / name, "w", newline="", encoding="utf-8") as out:
            csv.writer(out).writerows(rows)
    assert env.pipeline.run_ingestion_for_source(env.source.id).files_failed == 0
    with env.session_factory() as session:
        ids = {v.file_path.rsplit("/", 1)[-1]: v.id for v in session.execute(
            select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    return SimpleNamespace(ids=ids, engine=TableEngine(env.session_factory, env.pipeline._evidence_manager.store))


def run(lib, question, reply, files, *, recovery=True, combine=True, names=()):
    allowed = [lib.ids[f] for f in files]
    records = lib.engine.records(allowed)
    chunks = [p for r in records.values() for t in r["tables"] for row in t["rows"] for p in row["passages"]]
    planner = Planner(reply)
    out = TableQuery(lib.engine, planner, wide_superlatives=True, refuse_unmatched_filters=True, numeric_contract=True,
                     source_grounding=True, typed_schema=True, recovery=recovery, combine=combine
                     ).run(question, allowed, chunks, [lib.ids[n] for n in names])
    out.planner = planner
    return out


def two_parts(how, first=("deficit.csv", "Deficit", "Amount (in millions of dollars)"),
              second=("credit.csv", "Consumer credit", "Amount (in billions of dollars)")):
    def build(labels):
        def part(spec):
            return {"operation": "lookup", "table": labels[spec[0]], "filters": [{"column": "Item", "op": "eq", "value": spec[1]}],
                    "columns": [spec[2]]}
        return {"operation": "combine", "combine": how, "parts": [part(first), part(second)]}
    return build


Q_PCT = "The deficit was what percentage of the consumer credit outstanding?"
FILES = ["deficit.csv", "credit.csv"]


# -- combine -----------------------------------------------------------------------------------------------------


def test_two_documents_are_calculated_separately_and_no_unsupported_percentage_is_claimed(lib):
    out = run(lib, Q_PCT, two_parts("percent_of"), FILES)
    assert out.status == "answered", out.record.get("refusal")
    # Since the part-to-whole rule, a deficit is not stated as a percentage of an unrelated total: both figures are
    # reported with their own units and the answer says why nothing was computed.
    assert "37.05%" not in out.answer and "1832816" in out.answer.replace(",", "") and "4947.2" in out.answer
    assert "part-to-whole" in out.answer and len(out.record["parts"]) == 2
    docs = {e.source_display_name for e in out.evidence}
    assert len(docs) == 2  # each figure is cited from its own document


def test_the_same_request_is_refused_when_combine_is_off(lib):
    out = run(lib, Q_PCT, two_parts("percent_of"), FILES, combine=False)
    assert out.status != "answered"


def test_a_combination_the_question_does_not_ask_for_is_refused(lib):
    out = run(lib, "What were the deficit and the consumer credit outstanding?", two_parts("ratio"), FILES)
    assert out.status != "answered" or out.record.get("combine") == "report"


def test_report_gives_each_figure_without_arithmetic(lib):
    out = run(lib, "What were the deficit and the consumer credit outstanding?", two_parts("report"), FILES)
    assert out.status == "answered" and out.record["value"] is None
    assert "Combined result" not in out.answer and "1832816" in out.answer.replace(",", "")


def test_a_part_value_the_question_does_not_state_is_refused(lib):
    bad = two_parts("percent_of", second=("credit.csv", "Revolving", "Amount (in billions of dollars)"))
    out = run(lib, Q_PCT, bad, FILES)
    assert out.status != "answered" and "1300" not in plain(out.answer)


def test_a_scale_stated_by_one_source_only_is_not_combined(lib):
    plan = two_parts("percent_of", second=("plain.csv", "Consumer credit", "Amount"))
    out = run(lib, Q_PCT, plan, ["deficit.csv", "plain.csv"])
    assert out.status == "answered" and out.record["value"] is None  # both figures, no invented scale
    assert "not combined" in out.answer and "%" not in out.answer.split("Note:")[0].split("Part 2")[-1].split("Computed")[-1]


def test_identical_parts_collapse_to_one_ordinary_lookup_never_a_combination(lib):
    def same(labels):
        part = {"operation": "lookup", "table": labels["deficit.csv"], "filters": [{"column": "Item", "op": "eq", "value": "Deficit"}],
                "columns": ["Amount (in millions of dollars)"]}
        return {"operation": "combine", "combine": "ratio", "parts": [part, part]}
    out = run(lib, "How many times larger is the deficit than the deficit?", same, ["deficit.csv"])
    assert "combine" not in out.record and out.record.get("plan", {}).get("operation") == "lookup"


def test_a_part_naming_a_table_that_was_not_offered_is_refused(lib):
    def unknown(labels):
        built = two_parts("ratio")(labels)
        built["parts"][1]["table"] = "T9"
        return built
    out = run(lib, "How many times larger is the deficit than the consumer credit?", unknown, FILES)
    assert out.status != "answered"


def test_the_order_of_the_parts_must_match_how_many_times_larger(lib):
    out = run(lib, "How many times larger is the deficit than the consumer credit?", two_parts("ratio"), FILES)
    assert out.status != "answered"  # the deficit is the smaller figure: the first part is not "times larger"


def test_ratio_in_the_right_order_is_computed(lib):
    swapped = two_parts("ratio", first=("credit.csv", "Consumer credit", "Amount (in billions of dollars)"),
                        second=("deficit.csv", "Deficit", "Amount (in millions of dollars)"))
    out = run(lib, "How many times larger is the consumer credit than the deficit?", swapped, FILES)
    assert out.status == "answered" and "2.70" in out.answer  # 4.9472e12 / 1.832816e12


def test_the_planner_is_offered_the_combine_form_only_when_enabled(lib):
    on = run(lib, Q_PCT, two_parts("percent_of"), FILES)
    off = run(lib, Q_PCT, {"operation": "none"}, FILES, combine=False)
    assert "combine" in on.planner.system and "combine" not in off.planner.system


# -- validation that wrongly refused correct plans ---------------------------------------------------------------------


def test_a_year_month_key_is_the_month_the_question_names():
    assert _month_in_question("201601", "for january 2016, which dataset")
    assert _month_in_question("2016-01", "in jan. 2016")
    assert not _month_in_question("201613", "january 2016") and not _month_in_question("201701", "january 2016")


def test_a_stored_year_month_key_grounds_and_selects_the_row(lib):
    plan = {"operation": "lookup", "table": "T1", "filters": [{"column": "Date", "op": "eq", "value": "201601"}], "columns": ["Departure"]}
    ok = run(lib, "What was the departure in January 2016?", plan, ["noaa.csv"])
    assert ok.status == "answered" and "1.16" in ok.answer
    off = run(lib, "What was the departure in January 2016?", plan, ["noaa.csv"], recovery=False)
    assert off.status != "answered"
    wrong = run(lib, "What was the departure in March 2016?", plan, ["noaa.csv"])
    assert wrong.status != "answered"


def test_a_code_in_the_question_is_grounded_by_the_stored_number(lib):
    plan = {"operation": "difference", "table": "T1", "left": {"filters": [{"column": "Grade", "op": "eq", "value": "13"}], "column": "Step 10"},
            "right": {"filters": [{"column": "Grade", "op": "eq", "value": "13"}], "column": "Step 1"}}
    q = "How much more does a GS-13 earn at step 10 than at step 1?"
    ok = run(lib, q, plan, ["grade.csv"])
    assert ok.status == "answered" and "27,009" in ok.answer
    assert run(lib, q, plan, ["grade.csv"], recovery=False).status != "answered"
    other = {**plan, "left": {**plan["left"], "filters": [{"column": "Grade", "op": "eq", "value": "12"}]},
             "right": {**plan["right"], "filters": [{"column": "Grade", "op": "eq", "value": "12"}]}}
    assert run(lib, q, other, ["grade.csv"]).status != "answered"  # 12 is not what the question's code names


def test_a_year_heading_with_a_status_letter_carries_the_year(lib):
    plan = {"operation": "lookup", "table": "T1", "filters": [{"column": "Item", "op": "eq", "value": "Banks"}], "columns": ["2025", "2026F"]}
    q = "What did Banks hold in 2025, and what is the 2026 forecast for it?"
    ok = run(lib, q, plan, ["forecast.csv"])
    assert ok.status == "answered" and "116.2" in ok.answer and "NA" in ok.answer
    assert run(lib, q, plan, ["forecast.csv"], recovery=False).status != "answered"
    only = {**plan, "columns": ["2025"]}
    assert run(lib, q, only, ["forecast.csv"]).status != "answered"  # 2026 is still not used


def test_a_day_of_the_month_is_carried_by_the_tables_printed_caption():
    record = {"identity": {"file_name": "statements.pdf"}}
    table = {"columns": [{"id": "c1", "name": "Item", "header_path": ["Item"]}, {"id": "c2", "name": "2024", "header_path": ["2024"]}],
             "rows": [], "sheet": None}
    plan = parse_plan({"operation": "lookup", "table": "t", "filters": [{"column": "Item", "op": "eq", "value": "Total revenue"}], "columns": ["2024"]})
    q = "For the year ended June 30, 2024, what was total revenue?"
    with pytest.raises(Refusal):
        check_plan(plan, q, record, table)
    check_plan(plan, q, record, table, context=("STATEMENT OF ACTIVITIES Year Ended June 30, 2024",), relaxed=True)
    with pytest.raises(Refusal):  # a caption with another date does not carry it
        check_plan(plan, q, record, table, context=("Year Ended March 31, 2024",), relaxed=True)


# -- percent of one operand, line bound to its section ---------------------------------------------------------------


Q_NSF = "How many more doctorates were awarded in 2022 than in 2012, and what is that increase as a percentage of the 2012 number?"
NSF_PLAN = {"operation": "difference", "table": "T1", "left": {"filters": [{"column": "Year", "op": "eq", "value": "2022.0"}], "column": "Doctorate recipients"},
            "right": {"filters": [{"column": "Year", "op": "eq", "value": "2012.0"}], "column": "Doctorate recipients"}}


def test_a_difference_is_expressed_as_a_percentage_of_the_named_operand(lib):
    out = run(lib, Q_NSF, NSF_PLAN, ["nsf.csv"])
    assert out.status == "answered", out.record
    assert "6,653" in out.answer and "13.06%" in out.answer  # 6653 / 50943
    assert run(lib, Q_NSF, NSF_PLAN, ["nsf.csv"], recovery=False).status != "answered"


def test_the_base_is_the_named_operand_and_never_guessed():
    plan = parse_plan(NSF_PLAN)
    assert percent_base(plan, "what is that increase as a percentage of the 2012 number?") == "right"
    assert percent_base(plan, "what is that increase as a percentage of the 2022 number?") == "left"
    assert percent_base(plan, "what is that as a percentage of the number of graduates?") is None
    assert percent_base(plan, "what is that as a percentage of the 2012 and 2022 numbers?") is None
    assert percent_base(plan, "what is the difference?") is None


def _indented_table():
    def row(i, label):
        return {"id": f"r{i}", "cells": [{"column_id": "a", "value": label}, {"column_id": "b", "value": "1"}]}
    rows = [row(0, "Total farm debt"), row(1, "   Real estate"), row(2, "      Banks"), row(3, "      Farmer Mac"),
            row(4, "   Nonreal estate"), row(5, "      Banks"), row(6, "Other")]
    return {"columns": [{"id": "a", "name": "Column A", "header_path": ["Column A"], "kind": "text"}, {"id": "b", "name": "2025", "header_path": ["2025"]}],
            "rows": rows}


def test_a_line_is_bound_to_the_section_the_source_indents_it_under():
    table = _indented_table()
    plan = parse_plan({"operation": "lookup", "table": "t", "columns": ["2025"], "filters": [
        {"column": "Column A", "op": "eq", "value": "Banks"}, {"column": "Column A", "op": "eq", "value": "Real estate"}]})
    merged, notes = merge_parent_filters(plan, table)
    assert [f.value for f in merged.filters] == ["Banks"] and merged.filters[0].row_ids == ["r2"] and notes
    other = parse_plan({"operation": "lookup", "table": "t", "columns": ["2025"], "filters": [
        {"column": "Column A", "op": "eq", "value": "Banks"}, {"column": "Column A", "op": "eq", "value": "Nonreal"}]})
    assert merge_parent_filters(other, table)[0].filters[0].row_ids == ["r5"]
    none = parse_plan({"operation": "lookup", "table": "t", "columns": ["2025"], "filters": [
        {"column": "Column A", "op": "eq", "value": "Banks"}, {"column": "Column A", "op": "eq", "value": "Other"}]})
    assert merge_parent_filters(none, table)[0] == none  # "Other" has no line under it: nothing is bound
    unrelated = parse_plan({"operation": "lookup", "table": "t", "columns": ["2025"], "filters": [
        {"column": "Column A", "op": "eq", "value": "Banks"}, {"column": "Column A", "op": "eq", "value": "Total"}]})
    assert merge_parent_filters(unrelated, table)[0].filters[0].row_ids is None  # "Total" is not a whole word of the parent


# -- candidate tables ----------------------------------------------------------------------------------------------------


def test_one_table_of_every_document_is_offered_before_a_second_of_the_same(lib):
    allowed = [lib.ids[f] for f in ("nasa.csv", "noaa.csv", "deficit.csv")]
    records = lib.engine.records(allowed)
    # the first file's table has two ranked rows; the second file is named but retrieved nothing
    ranked = [p for v in (lib.ids["nasa.csv"],) for t in records[v]["tables"] for r in t["rows"] for p in r["passages"]]
    q = TableQuery(lib.engine, Planner({}), recovery=True, max_tables=2)
    named = [lib.ids["noaa.csv"]]
    offered = [v for v, _, _ in q.candidates(records, ranked, named, "q", allowed)]
    assert set(offered) == {lib.ids["nasa.csv"], lib.ids["noaa.csv"]}
    plain = TableQuery(lib.engine, Planner({}), recovery=False, max_tables=2)
    assert [v for v, _, _ in plain.candidates(records, ranked, named, "q", allowed)][0] == lib.ids["nasa.csv"]


def test_a_question_naming_two_sources_by_distinctive_words_offers_both_files():
    files = {"v1": "/x/nasa_giss_gistemp_global_monthly_anomalies.csv", "v2": "/x/noaa_ncei_global_land_ocean_temperature_departures.csv",
             "v3": "/x/treasury_monthly_treasury_statement_fy2024_sep.pdf", "v4": "/x/treasury_reporting_rates_of_exchange.csv",
             "v5": "/x/fed_g19_consumer_credit.pdf"}
    both = unified.source_name_hints("For January 2016, which dataset reported the larger anomaly, NASA GISTEMP or NOAA?", files, files)
    assert set(both) == {"v1", "v2"}
    one = unified.source_name_hints("In the Monthly Treasury Statement, what were the receipts?", files, files)
    assert one == ("v3",)  # three distinctive words; "treasury" alone does not pick the exchange-rates file
    assert unified.source_name_hints("What is the capital of France?", files, files) == ()
    assert unified.source_name_hints("global anomaly in the data", files, files) == ()  # common words are not distinctive



def test_percent_of_difference_names_its_base_and_refuses_when_unclear():
    from decimal import Decimal
    from types import SimpleNamespace as NS

    from docket.intelligence.tables import combine as c

    def plan(year):
        return NS(filters=[NS(texts=[year])])

    def part(n):
        return NS(operation="lookup", operands=[NS(number=str(n), unit=None)], unit=None, value=None)

    combined = c.Combined("difference", [part(57596), part(50943)], Decimal(6653))
    q = "how many more in 2022 than in 2012, and that increase as a percentage of the 2012 number?"
    note = c.percent_of_difference(q, [plan("2022"), plan("2012")], combined)
    assert "13.06%" in note and "second figure (50943)" in note
    assert c.percent_of_difference("how many more in 2022 than 2012?", [plan("2022"), plan("2012")], combined) is None
    assert c.percent_of_difference("difference as a percentage of 2022 and 2012", [plan("2022"), plan("2012")], combined) is None


def test_words_support_reads_how_many_more():
    from docket.intelligence.tables.combine import words_support

    assert words_support("difference", "How many more doctorates were awarded in 2022 than in 2012?")
    assert not words_support("difference", "What were the doctorates in 2022 and in 2012?")


def test_reading_a_date_leaves_decimal_precision_alone():
    from decimal import getcontext

    from docket.intelligence.tables import temporal

    temporal._recognizer.cache_clear()
    before = getcontext().prec
    assert temporal.canonical("March 2027") == "2027-03"
    assert getcontext().prec == before
