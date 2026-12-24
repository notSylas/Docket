"""Worker recovery (regression items): period-scope averages, units carried from the source, date differences, two-step
extremum lookups. Real engine over scratch CSVs, canned planner, no model. Every acceptance has a refusing counterpart.
Fixtures are invented."""

from __future__ import annotations

from tests.unit._plain import plain

import csv
import json
import re
from types import SimpleNamespace

import pytest
from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.models import EvidenceVersion, VersionStatus
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.query import TableQuery

MARGINS = [["Product line", "Q1", "Q2", "Q3", "Q4"], ["Dairy", "40.5%", "37.8%", "35.3%", "40.9%"],
           ["Frozen meals", "26.4%", "27.3%", "29.3%", "26.6%"], ["Beverages", "39.0%", "36.5%", "40.7%", "43.8%"]]
FILES = {"margins.csv": MARGINS}


class Planner:
    def __init__(self, reply):
        self.reply, self.calls = reply, 0

    def generate(self, *, system="", prompt="", **_):
        self.calls += 1
        labels = {m.group(2): m.group(1) for m in re.finditer(r'(T\d+): file "([^"]+)"', prompt)}
        return json.dumps(self.reply(labels) if callable(self.reply) else self.reply)


@pytest.fixture()
def lib(env: SimpleNamespace, monkeypatch):
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    for name, rows in FILES.items():
        with open(env.folder / name, "w", newline="", encoding="utf-8") as out:
            csv.writer(out).writerows(rows)
    assert env.pipeline.run_ingestion_for_source(env.source.id).files_failed == 0
    with env.session_factory() as session:
        ids = {v.file_path.rsplit("/", 1)[-1]: v.id for v in session.execute(
            select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    return SimpleNamespace(ids=ids, engine=TableEngine(env.session_factory, env.pipeline._evidence_manager.store))


def run(lib, question, reply, files, **flags):
    allowed = [lib.ids[f] for f in files]
    records = lib.engine.records(allowed)
    chunks = [p for r in records.values() for t in r["tables"] for row in t["rows"] for p in row["passages"]]
    out = TableQuery(lib.engine, Planner(reply), wide_superlatives=True, refuse_unmatched_filters=True, numeric_contract=True,
                     source_grounding=True, typed_schema=True, recovery=True, combine=True, **flags).run(question, allowed, chunks, [])
    return out


def plan(**kw):
    return lambda labels: {"table": labels["margins.csv"], **kw}


# ---- NC13: an average over the periods the question names covers every period column
def test_an_average_over_the_four_quarters_enumerates_the_quarter_columns(lib):
    q = "What was the simple average of the four quarterly gross margins for Frozen meals? Two decimal places."
    out = run(lib, q, plan(operation="average", column="Q1", filters=[{"column": "Product line", "op": "eq", "value": "Frozen meals"}]),
              ["margins.csv"])
    assert out.status == "answered", out.record.get("refusal")
    assert "27.4" in out.answer and "1 of 4" not in out.answer  # (26.4+27.3+29.3+26.6)/4 = 27.4
    assert out.record["plan"]["operation"] == "row_average" and len(out.record["plan"]["columns"]) == 4


def test_the_same_average_without_a_period_claim_stays_on_the_named_column(lib):
    out = run(lib, "What was the average gross margin for Frozen meals in Q1?",
              plan(operation="average", column="Q1", filters=[{"column": "Product line", "op": "eq", "value": "Frozen meals"}]), ["margins.csv"])
    assert out.record["plan"]["operation"] == "average"


def test_an_average_whose_row_is_not_pinned_is_not_widened(lib):
    q = "What was the simple average of the four quarterly gross margins?"
    out = run(lib, q, plan(operation="average", column="Q1", filters=[]), ["margins.csv"])
    assert out.record.get("plan", {}).get("operation") != "row_average"


# ---- NC09: a caption's bare "points" clause is the unit of the columns the money clause is not about
def test_a_bare_points_clause_is_the_unit_of_the_score_columns_and_not_of_the_prices():
    from docket.intelligence.tables import units

    found = units.declaration_statements("Table 1: Tender evaluation scores (points; prices in GBP thousands)", "caption")
    score = {"name": "Combined score", "header_path": ["Combined score"]}
    price = {"name": "Bid price", "header_path": ["Bid price"]}
    for_score = [f for f in found if units.applies_to_column(f, score)]
    for_price = [f for f in found if units.applies_to_column(f, price)]
    assert [m for f in for_score for m in f["measure"]] == ["points"] and not [c for f in for_score for c in f["currency"]]
    assert [c for f in for_price for c in f["currency"]] == ["GBP"] and not [m for f in for_price for m in f["measure"]]


def test_points_is_read_only_as_a_whole_clause():
    from docket.intelligence.tables import units

    assert not units.declaration_statements("Table 1: Grade points awarded to the best (and worst) bids", "caption")
    assert units.declaration_statements("Table 1: Scores (points)", "caption")[0]["measure"] == ["points"]


def _caption_table():
    cols = [{"id": "c0", "name": "Bidder", "header_path": ["Bidder"]}, {"id": "c1", "name": "Combined score", "header_path": ["Combined score"]},
            {"id": "c2", "name": "Bid price", "header_path": ["Bid price"]}]
    row = {"id": "r1", "cells": [{"column_id": "c0", "value": "Axiom"}, {"column_id": "c1", "value": "79.5"}, {"column_id": "c2", "value": "1,840"}]}
    return {"id": "t", "columns": cols, "rows": [row], "preamble": [
        {"declaration": True, "basis": "caption", "cells": {"c": "Table 1: Tender evaluation scores (points; prices in GBP thousands)"}}]}, row


def test_the_unit_of_a_score_cell_is_points_from_the_caption_and_the_price_keeps_its_currency():
    from docket.intelligence.tables.units import unit_info

    table, row = _caption_table()
    score = unit_info(table, table["columns"][1], row, row["cells"][1])
    price = unit_info(table, table["columns"][2], row, row["cells"][2])
    assert score.status == "stated" and str(score.unit) == "points"
    assert price.status == "stated" and "GBP" in str(price.unit) and "points" not in str(price.unit)


def test_a_table_with_no_caption_unit_stays_without_one():
    from docket.intelligence.tables.units import unit_info

    table, row = _caption_table()
    table["preamble"] = []
    assert unit_info(table, table["columns"][1], row, row["cells"][1]).status == "not_stated"



# ---- LD03: a measure the source states by an explicit stating verb ("Intervals are given in operating hours.")
def test_a_measure_stated_by_a_stating_verb_is_a_declaration_about_its_subject():
    from docket.documents.parsing.table_context import is_declaration
    from docket.intelligence.tables import units

    sentence = "Inspection intervals are given in operating hours."
    assert is_declaration(sentence)
    found = units.declaration_statements(sentence, "paragraph")
    assert found and found[0]["measure"] == ["hours"]
    interval = {"name": "Interval", "header_path": ["Interval"]}
    other = {"name": "Torque", "header_path": ["Torque"]}
    assert units.applies_to_column(found[0], interval) and not units.applies_to_column(found[0], other)


def test_a_bare_in_or_an_unrelated_sentence_is_not_a_unit_declaration():
    from docket.documents.parsing.table_context import is_declaration

    assert not is_declaration("Payment is due in 30 days.")
    assert not is_declaration("The seal was inspected in operating hours of the afternoon shift.")
    assert not is_declaration("Inspect all seals during each service visit.")


# ---- TV10: a difference between two dated rows is a number of days
MILESTONES = [["Project", "Completed", "Due to open"], ["Flood barrier west", "14 March 2025", ""],
              ["Riverside footbridge", "", "30 June 2025"], ["Canal lock", "2025-02-01", "2025-05-01"], ["Depot", "n/a", "tbc"]]


def side(project, column):
    return {"filters": [{"column": "Project", "op": "eq", "value": project}], "column": column}


@pytest.fixture()
def dates(lib, env):
    with open(env.folder / "milestones.csv", "w", newline="", encoding="utf-8") as out:
        csv.writer(out).writerows(MILESTONES)
    assert env.pipeline.run_ingestion_for_source(env.source.id).files_failed == 0
    with env.session_factory() as session:
        lib.ids = {v.file_path.rsplit("/", 1)[-1]: v.id for v in session.execute(
            select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)).scalars()}
    return lib


def date_plan(left, right):
    return lambda labels: {"operation": "difference", "table": labels["milestones.csv"], "left": left, "right": right}


def test_days_between_two_dated_rows_are_counted_from_the_printed_dates(dates):
    q = "How many days after Flood barrier west was completed is the Riverside footbridge due to open?"
    out = run(dates, q, date_plan(side("Riverside footbridge", "Due to open"), side("Flood barrier west", "Completed")), ["milestones.csv"])
    assert out.status == "answered", (out.record.get("refusal"), out.answer)
    assert "108 days" in out.answer  # 14 March -> 30 June 2025 (17 + 30 + 31 + 30)


def test_iso_dates_in_the_same_column_give_days_and_a_negative_difference_keeps_its_sign(dates):
    out = run(dates, "How many days after the Canal lock was completed is the Canal lock due to open?",
              date_plan(side("Canal lock", "Due to open"), side("Canal lock", "Completed")), ["milestones.csv"])
    assert out.status == "answered" and "89 days" in out.answer
    back = run(dates, "How many days after the Canal lock is due to open was the Canal lock completed?",
               date_plan(side("Canal lock", "Completed"), side("Canal lock", "Due to open")), ["milestones.csv"])
    assert back.status == "answered" and "-89 days" in back.answer


def test_a_cell_that_is_not_a_date_or_a_date_against_a_plain_number_is_refused(dates):
    q = "How many days after the Depot was completed is the Canal lock due to open?"
    out = run(dates, q, date_plan(side("Canal lock", "Due to open"), side("Depot", "Completed")), ["milestones.csv"])
    assert out.status != "answered"
    assert "days" not in out.answer or "No figure" in out.answer
