"""DQC-2: supported alternatives, source versions, completed values, heading rows (flag `table_alternatives`).
Every acceptance has a refusing counterpart. Real engine over scratch CSVs, canned planner, no model."""

from __future__ import annotations

from tests.unit._plain import plain

import csv
import json
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.models import EvidenceVersion, VersionStatus
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.query import TableQuery, complete_truncated_values
from docket.intelligence.tables.question import check_plan

STAFF_BLANK = [["job_title", "department", "salary"], ["LIEUTENANT", "FIRE", "150000"], ["LIEUTENANT", "FIRE", ""],
               ["LIEUTENANT", "POLICE", "165000"]]
STAFF2 = [["job_title", "department", "salary"], ["LIEUTENANT", "NORTH POLICE", "1"], ["LIEUTENANT", "SOUTH POLICE", "2"], ["LIEUTENANT", "FIRE", "3"]]
STAFF_TOTAL = [["job_title", "department", "salary"], ["LIEUTENANT", "FIRE", "1"], ["LIEUTENANT", "POLICE", "2"], ["LIEUTENANT", "ALL DEPARTMENTS", "3"]]
NASA = [["Year", "Jan", "J-D", "D-N", "DJF"], ["2022", ".9", ".89", ".86", ".8"], ["2023", ".87", "1.17", "1.12", ".88"]]
STAFF = [["job_title", "department", "salary"],
         ["LIEUTENANT", "FIRE", "150000"], ["LIEUTENANT", "FIRE", "152000"],
         ["LIEUTENANT", "POLICE", "165000"], ["LIEUTENANT", "POLICE", "170000"],
         ["LIEUTENANT-EMT", "FIRE", "99000"], ["CAPTAIN", "POLICE", "190000"]]
FEES24 = [["Fee Description", "Fee"], ["WALL", "$513"], ["MAILBOX", "$92"]]
FEES25 = [["Fee Description", "Fee"], ["WALL", "$540"], ["MAILBOX", "$92"]]
OTHER = [["Fee Description", "Fee"], ["FENCE", "$300"]]
STATUS = [["Filing Status", "Standard Deduction"],
          ["Single and Married Individuals Filing Separate Returns (§ 1(j)(2)(C))", "$14,600"],
          ["Married Individuals Filing Joint Returns and Surviving Spouses (§ 1(j)(2)(A))", "$29,200"],
          ["Heads of Households (§ 1(j)(2)(B))", "$21,900"]]
DEBT = [["item", "year 2023", "year 2024"], ["Real estate", "", ""], ["Farm Credit System", "170", "182"], ["Nonreal estate", "", ""],
        ["Farm Credit System", "70", "76"], ["Banks", "5", "6"]]
GROUPED = [["Fee Description", "Notes", "Fee"], ["CONDITIONAL USE PERMIT", "", ""], ["NEW", "residential", "$6,406"],
           ["MAILBOX", "", ""], ["WALL", "", "$513"]]
CITY = [["name", "department", "pay"]] + [[f"P{i}", f"DEPT {i}", str(1000 + i)] for i in range(70)]


class Canned:
    def __init__(self, reply):
        self.reply = reply

    def generate(self, **_):
        return json.dumps(self.reply)


@pytest.fixture()
def lib(env: SimpleNamespace, monkeypatch):
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    for name, rows in {"staff.csv": STAFF, "fees_2024.csv": FEES24, "fees_2025.csv": FEES25, "other.csv": OTHER,
                       "status.csv": STATUS, "nasa.csv": NASA, "staff_total.csv": STAFF_TOTAL, "staff2.csv": STAFF2, "debt.csv": DEBT, "staff_blank.csv": STAFF_BLANK, "grouped.csv": GROUPED, "city.csv": CITY}.items():
        with open(env.folder / name, "w", newline="", encoding="utf-8") as out:
            csv.writer(out).writerows(rows)
    assert env.pipeline.run_ingestion_for_source(env.source.id).files_failed == 0
    with env.session_factory() as session:
        ids = {v.file_path.rsplit("/", 1)[-1]: v.id for v in session.execute(
            select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    engine = TableEngine(env.session_factory, env.pipeline._evidence_manager.store)
    return SimpleNamespace(ids=ids, engine=engine)


def run(lib, question, reply, files, *, alternatives=True):
    allowed = [lib.ids[f] for f in files]
    records = lib.engine.records(allowed)
    chunks = [p for r in records.values() for t in r["tables"] for row in t["rows"] for p in row["passages"]]
    return TableQuery(lib.engine, Canned(reply), wide_superlatives=True, refuse_unmatched_filters=True, numeric_contract=True,
                      source_grounding=True, alternatives=alternatives).run(question, allowed, chunks, [])


def avg(dept):
    return {"operation": "average", "table": "T1", "column": "salary", "filters": [
        {"column": "job_title", "op": "eq", "value": "LIEUTENANT"}, {"column": "department", "op": "eq", "value": dept}]}


Q_AVG = "What is the average salary of a LIEUTENANT in the staff data?"


def test_source_derived_category_is_presented_as_each_reading(lib):
    out = run(lib, Q_AVG, avg("POLICE"), ["staff.csv"])
    assert out.status == "answered" and out.record["outcome"] == "source_categories"
    text = out.answer
    assert "department is FIRE" in text and "151,000" in text and "department is POLICE" in text and "167,500" in text
    assert "LIEUTENANT-EMT" not in text and "CAPTAIN" not in text and "159" not in plain(text)  # nothing pooled or mixed in
    assert [a["label"] for a in out.record["alternatives"]] == ["department is FIRE", "department is POLICE"]


def test_the_same_question_is_refused_without_the_flag(lib):
    out = run(lib, Q_AVG, avg("POLICE"), ["staff.csv"], alternatives=False)
    assert out.status != "answered"


def test_a_value_the_question_names_is_a_constraint_not_an_alternative(lib):
    out = run(lib, "What is the average salary of a LIEUTENANT in the police department?", avg("POLICE"), ["staff.csv"])
    assert out.status == "answered" and "outcome" not in out.record and "167,500" in out.answer


def test_a_planner_choice_that_contradicts_the_question_is_not_turned_into_alternatives(lib):
    out = run(lib, "What is the average salary of a LIEUTENANT in the fire department?", avg("POLICE"), ["staff.csv"])
    assert out.status != "answered"


def test_a_high_cardinality_column_is_never_enumerated(lib):
    reply = {"operation": "average", "table": "T1", "column": "pay", "filters": [{"column": "department", "op": "eq", "value": "DEPT 3"}]}
    out = run(lib, "What is the average pay in the city data?", reply, ["city.csv"])
    assert out.status != "answered"


def lookup(value="WALL"):
    return {"operation": "lookup", "table": "T1", "columns": ["Fee"], "filters": [{"column": "Fee Description", "op": "eq", "value": value}]}


def test_versions_are_each_reported_with_their_document(lib):
    out = run(lib, "What is the fee for a WALL?", lookup(), ["fees_2024.csv", "fees_2025.csv"])
    assert out.status == "answered" and out.record["outcome"] == "source_versions"
    assert "fees_2024.csv" in out.answer and "$513" in out.answer and "fees_2025.csv" in out.answer and "$540" in out.answer
    assert "different figures" in out.answer


def test_equal_versions_are_said_to_agree_and_are_still_attributed(lib):
    out = run(lib, "What is the fee for a MAILBOX?", lookup("MAILBOX"), ["fees_2024.csv", "fees_2025.csv"])
    assert out.status == "answered" and "same figure" in out.answer and out.answer.count("$92") >= 2


def test_a_table_that_cannot_answer_is_never_offered_as_a_version(lib):
    out = run(lib, "What is the fee for a WALL?", lookup(), ["fees_2024.csv", "other.csv"])
    assert "outcome" not in out.record and "$300" not in (out.answer or "")  # the plan fits one table only: no alternatives


def test_only_authorized_versions_are_ever_offered(lib):
    out = run(lib, "What is the fee for a WALL?", lookup(), ["fees_2024.csv"])
    assert "$540" not in (out.answer or "") and "fees_2025" not in (out.answer or "")
    assert "outcome" not in out.record


def test_versions_are_not_presented_without_the_flag(lib):
    out = run(lib, "What is the fee for a WALL?", lookup(), ["fees_2024.csv", "fees_2025.csv"], alternatives=False)
    assert out.status != "answered"


def test_a_shortened_filter_value_is_completed_to_the_one_stored_value(lib):
    reply = {"operation": "lookup", "table": "T1", "columns": ["Standard Deduction"],
             "filters": [{"column": "Filing Status", "op": "eq", "value": "Married Individuals Filing Joint Returns and Surviving Spous…"}]}
    out = run(lib, "What is the standard deduction for married individuals filing jointly?", reply, ["status.csv"])
    assert out.status == "answered" and "$29,200" in out.answer
    assert out.record["normalized"][0]["action"] == "completed_truncated_value"


def test_a_shortened_value_with_two_candidates_is_left_alone(lib):
    plan = parse_plan({"operation": "lookup", "table": "T1", "columns": ["Standard Deduction"],
                       "filters": [{"column": "Filing Status", "op": "eq", "value": "Heads…"}]})
    table = {"columns": [{"id": "c", "name": "Filing Status"}], "rows": [
        {"cells": [{"column_id": "c", "value": "Heads of A"}]}, {"cells": [{"column_id": "c", "value": "Heads of B"}]}]}
    assert complete_truncated_values(plan, table)[1] == []


def test_a_blank_figure_on_a_heading_row_is_not_called_empty(lib):
    reply = {"operation": "lookup", "table": "T1", "columns": ["Fee"], "filters": [{"column": "Fee Description", "op": "eq", "value": "CONDITIONAL USE PERMIT"}]}
    out = run(lib, "What is the fee for a CONDITIONAL USE PERMIT?", reply, ["grouped.csv"])
    assert out.status != "answered" or "empty" not in out.answer


def test_a_real_blank_in_a_populated_row_is_still_reported_as_blank(lib):
    reply = {"operation": "lookup", "table": "T1", "columns": ["Notes"], "filters": [{"column": "Fee Description", "op": "eq", "value": "WALL"}]}
    out = run(lib, "What are the notes for a WALL?", reply, ["grouped.csv"])
    assert out.status == "answered" and "empty" in out.answer


# unique completion of a named value (check_plan level)
_TABLE = {"columns": [{"id": "c0", "name": "Filing Status"}], "rows": [
    {"id": f"r{i}", "cells": [{"column_id": "c0", "value": v}], "passages": []} for i, v in enumerate(
        ["Single and Married Individuals Filing Separate Returns", "Married Individuals Filing Joint Returns and Surviving Spouses", "Heads of Households"])]}
_REC = {"identity": {"file_name": "x.csv"}}


def _check(question, value, on=True):
    plan = parse_plan({"operation": "lookup", "table": "T1", "columns": ["Filing Status"], "filters": [{"column": "Filing Status", "op": "eq", "value": value}]})
    check_plan(plan, question, _REC, _TABLE, source_grounding=on)


def test_unique_completion_grounds_a_value_the_question_names_in_its_own_inflection():
    _check("deduction for married individuals filing jointly", "Married Individuals Filing Joint Returns and Surviving Spouses")


def test_unique_completion_is_off_without_the_flag():
    with pytest.raises(Refusal):
        _check("deduction for married individuals filing jointly", "Married Individuals Filing Joint Returns and Surviving Spouses", on=False)


def test_a_short_or_shared_run_is_not_a_completion():
    with pytest.raises(Refusal):
        _check("deduction for married individuals", "Married Individuals Filing Joint Returns and Surviving Spouses")
    with pytest.raises(Refusal):  # "individuals filing" is a run of 2 in both values
        _check("deduction for individuals filing", "Married Individuals Filing Joint Returns and Surviving Spouses")


def test_an_alternative_with_a_missing_operand_withdraws_the_whole_presentation(lib):
    out = run(lib, Q_AVG, avg("POLICE"), ["staff_blank.csv"])
    assert "outcome" not in out.record  # one reading cannot be computed reliably: nothing is half-presented


def test_the_planner_gets_the_multiple_readings_note_only_with_the_flag(lib):
    seen = []

    class Spy(Canned):
        def generate(self, **kw):
            seen.append(kw["system"])
            return super().generate(**kw)

    allowed = [lib.ids["staff.csv"]]
    records = lib.engine.records(allowed)
    chunks = [p for r in records.values() for t in r["tables"] for row in t["rows"] for p in row["passages"]]
    for flag in (False, True):
        TableQuery(lib.engine, Spy(avg("POLICE")), alternatives=flag).run(Q_AVG, allowed, chunks, [])
    assert "do not pick one" not in seen[0] and "do not pick one" in seen[1]


def test_a_label_on_two_rows_is_reported_once_per_row_under_its_own_heading(lib):
    reply = {"operation": "lookup", "table": "T1", "columns": ["year 2024"], "filters": [{"column": "item", "op": "eq", "value": "Farm Credit System"}]}
    out = run(lib, "How much did the Farm Credit System hold in 2024?", reply, ["debt.csv"])
    assert out.status == "answered", out.record.get("refusal")
    assert out.record["outcome"] == "source_rows" and "182" in out.answer and "76" in out.answer
    assert "258" not in plain(out.answer)  # never combined


def test_a_label_on_two_rows_stays_refused_without_the_flag(lib):
    reply = {"operation": "lookup", "table": "T1", "columns": ["year 2024"], "filters": [{"column": "item", "op": "eq", "value": "Farm Credit System"}]}
    out = run(lib, "How much did the Farm Credit System hold in 2024?", reply, ["debt.csv"], alternatives=False)
    assert out.status != "answered"


def test_a_question_that_names_part_of_the_planners_pick_is_a_constraint_not_a_free_choice(lib):
    out = run(lib, "What is the average salary of a LIEUTENANT in the police unit?", avg("NORTH POLICE"), ["staff2.csv"])
    assert "outcome" not in out.record and out.status != "answered"


def test_a_total_line_among_the_values_is_not_a_parallel_category(lib):
    out = run(lib, Q_AVG, avg("POLICE"), ["staff_total.csv"])
    assert "outcome" not in out.record and out.status != "answered"


def test_an_undefined_abbreviation_column_is_stated_as_such_without_reading_its_siblings(lib):
    reply = {"operation": "lookup", "table": "T1", "columns": ["J-D"], "filters": [{"column": "Year", "op": "eq", "value": "2023"}]}
    out = run(lib, "What was the annual anomaly for 2023?", reply, ["nasa.csv"])
    assert out.status == "answered" and "1.17" in out.answer
    assert "abbreviation that the file does not define" in out.answer and "D-N" in out.answer and "1.12" not in plain(out.answer)


def test_an_ordinary_heading_gets_no_abbreviation_note(lib):
    reply = {"operation": "lookup", "table": "T1", "columns": ["Jan"], "filters": [{"column": "Year", "op": "eq", "value": "2023"}]}
    out = run(lib, "What was the Jan value for 2023?", reply, ["nasa.csv"])
    assert out.status == "answered" and "abbreviation" not in out.answer


def test_a_definition_printed_with_the_table_suppresses_the_abbreviation_note():
    from docket.intelligence.tables.query import undefined_abbreviation_note
    plan = parse_plan({"operation": "lookup", "table": "T1", "columns": ["J-D"], "filters": [{"column": "Year", "op": "eq", "value": "2023"}]})
    table = {"columns": [{"id": "a", "name": "Year"}, {"id": "b", "name": "J-D"}, {"id": "c", "name": "D-N"}], "rows": []}
    assert undefined_abbreviation_note(plan, table, ("Year, J-D, D-N",)) is not None
    assert undefined_abbreviation_note(plan, table, ("J-D = January to December mean",)) is None


def test_the_planner_is_shown_the_rows_whose_labels_share_a_rare_word_with_the_question():
    from docket.intelligence.tables.query import describe
    rows = [[str(i), f"line {i}", str(100 + i)] for i in range(1, 30)] + [["30", "Hospitals", "5"], ["31", "Hospitals", "7"]]
    table = {"id": "t", "sheet": None, "columns": [{"id": f"c{i}", "name": n, "header_path": []} for i, n in enumerate(["No", "Description", "Amount"])],
             "rows": [{"id": f"r{j}", "passages": [], "locator": {"row": j + 2}, "cells": [{"column_id": f"c{i}", "value": v} for i, v in enumerate(r)]}
                      for j, r in enumerate(rows)]}
    record = {"identity": {"file_name": "x.xlsx"}}
    text = describe("T1", record, table, "What was the total for hospitals?", matching_labels=True)
    assert '"Hospitals" (on 2 different rows' in text
    assert "sharing a word" not in describe("T1", record, table, "What was the total for hospitals?")
