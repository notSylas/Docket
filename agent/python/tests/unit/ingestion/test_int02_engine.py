"""INT-02: grouped aggregation, argmax/argmin, cross-column sums and DOCX tables, on invented data of several shapes.
Expected figures are worked out in the comments, not by the engine."""

from __future__ import annotations

import csv
from types import SimpleNamespace

import docx
import pytest

from docket.core.config import Settings
from docket.documents.structure.reader import StructureReader
from docket.intelligence.tables.answer import render
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.plan_schema import plan_json_schema


@pytest.fixture()
def lib(env: SimpleNamespace, monkeypatch) -> SimpleNamespace:
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    store = env.pipeline._evidence_manager.store
    monkeypatch.setattr(env.pipeline._parser, "_capture_structure", True)
    env.engine = TableEngine(env.session_factory, store)
    env.reader = StructureReader(env.session_factory, store)

    def ingest() -> list[str]:
        result = env.pipeline.run_ingestion_for_source(env.source.id)
        assert result.files_failed == 0, [f.error for f in result.file_results]
        from sqlalchemy import select

        from docket.core.db.models import EvidenceVersion, VersionStatus

        with env.session_factory() as session:
            return list(session.execute(select(EvidenceVersion.id).where(EvidenceVersion.status == VersionStatus.READY)).scalars())

    env.ingest = ingest
    return env


def _csv(lib, name, rows):
    with open(lib.folder / name, "w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows(rows)


def _docx(lib, name, rows):
    document = docx.Document()
    document.add_paragraph("Quarterly figures, in thousands of pounds.")
    table = document.add_table(rows=len(rows), cols=len(rows[0]))
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    document.save(str(lib.folder / name))


def _table(lib, versions, name):
    for record in lib.engine.records(versions).values():
        if record["identity"]["file_name"] == name:
            return record["tables"][0]["id"]
    raise AssertionError(name)


def _run(lib, versions, name, **plan):
    return lib.engine.execute({"table": _table(lib, versions, name), **plan}, versions)


def _refused(lib, versions, name, **plan) -> Refusal:
    with pytest.raises(Refusal) as caught:
        _run(lib, versions, name, **plan)
    return caught.value


def f(column, value, op="eq"):
    return {"column": column, "op": op, "value": value}


ENERGY = [
    ["Day", "Site", "Month", "Output MWh", "Loss MWh"],
    ["1", "North", "2025-06", "100.5", "1"],
    ["2", "North", "2025-06", "200.25", "2"],
    ["3", "South", "2025-07", "150", "3"],
    ["4", "South", "2025-07", "260.75", "4"],
    ["5", "North", "2025-08", "90", "5"],
]


@pytest.fixture()
def energy(lib):
    _csv(lib, "energy.csv", ENERGY)
    return lib, lib.ingest()


# 2025-06: 300.75; 2025-07: 410.75; 2025-08: 90
@pytest.mark.parametrize(("pick", "label", "value"), [("max", "2025-07", "410.75"), ("min", "2025-08", "90")])
def test_grouped_sum_picks_the_highest_or_lowest_group(energy, pick, label, value):
    lib, versions = energy
    result = _run(lib, versions, "energy.csv", operation="group", group_by="Month", aggregate="sum", column="Output MWh", pick=pick)
    assert result.value == value and result.verification == "verified"
    assert label in render(result) and result.groups[0]["group"] == label


def test_grouped_listing_gives_every_group_in_order_of_appearance(energy):
    lib, versions = energy
    result = _run(lib, versions, "energy.csv", operation="group", group_by="Site", aggregate="sum", column="Output MWh", pick="all")
    assert [(g["group"], g["value"]) for g in result.groups] == [("North", "390.75"), ("South", "410.75")]


def test_group_respects_filters_and_every_row_is_an_operand(energy):
    lib, versions = energy
    result = _run(lib, versions, "energy.csv", operation="group", group_by="Month", aggregate="sum", column="Output MWh",
                  filters=[f("Site", "North")], pick="max")
    assert result.value == "300.75" and len(result.operands) == 3  # 100.5 + 200.25 and the 90 of the other group


def test_group_count_needs_no_column_and_other_aggregates_do(energy):
    lib, versions = energy
    result = _run(lib, versions, "energy.csv", operation="group", group_by="Month", aggregate="count", pick="max")
    assert result.value == "2"
    with pytest.raises(Exception):
        parse_plan({"table": "x", "operation": "group", "group_by": "Month", "aggregate": "sum"})


def test_tied_groups_are_named_not_picked_silently(lib):
    _csv(lib, "tie.csv", [["Team", "Points"], ["a", "5"], ["b", "5"], ["c", "1"]])
    versions = lib.ingest()
    result = _run(lib, versions, "tie.csv", operation="group", group_by="Team", aggregate="sum", column="Points", pick="max")
    text = render(result) + " ".join(result.notes)
    assert "a" in text and "b" in text and "tie" in text.lower()


def test_group_by_a_missing_column_or_a_text_measure_is_refused(energy):
    lib, versions = energy
    assert _refused(lib, versions, "energy.csv", operation="group", group_by="Nonexistent", aggregate="sum", column="Output MWh", pick="max")
    assert _refused(lib, versions, "energy.csv", operation="group", group_by="Month", aggregate="sum", column="Site", pick="max")


def test_columns_sum_adds_every_listed_column_over_the_selected_rows(energy):
    lib, versions = energy
    result = _run(lib, versions, "energy.csv", operation="columns_sum", columns=["Output MWh", "Loss MWh"], filters=[f("Site", "South")])
    assert result.value == "417.75" and len(result.operands) == 4  # 150 + 3 + 260.75 + 4
    assert "417.75" in render(result)


def test_columns_sum_refuses_a_missing_value_instead_of_treating_it_as_zero(lib):
    _csv(lib, "gaps.csv", [["Item", "A", "B"], ["x", "1", ""], ["y", "2", "3"]])
    versions = lib.ingest()
    assert _refused(lib, versions, "gaps.csv", operation="columns_sum", columns=["A", "B"])


def test_columns_sum_refuses_one_column_and_mixed_units(lib):
    with pytest.raises(Exception):
        parse_plan({"table": "x", "operation": "columns_sum", "columns": ["A"]})
    _csv(lib, "mixed.csv", [["Item", "Cost (GBP)", "Cost (USD)"], ["x", "1", "2"]])
    versions = lib.ingest()
    assert _refused(lib, versions, "mixed.csv", operation="columns_sum", columns=["Cost (GBP)", "Cost (USD)"])


# ---- DOCX tables run through the same engine -----------------------------------------------------------------------------
DOCX = [["Region", "Q1", "Q2"], ["North", "10.5", "20"], ["South", "7", "8.25"], ["Total", "17.5", "28.25"]]


def test_a_docx_table_executes_like_any_other_table(lib):
    _docx(lib, "report.docx", DOCX)
    versions = lib.ingest()
    result = _run(lib, versions, "report.docx", operation="sum", column="Q2", filters=[f("Region", "Total", "ne")])
    assert result.value == "28.25" and result.verification == "verified"
    assert _run(lib, versions, "report.docx", operation="lookup", filters=[f("Region", "South")], columns=["Q1"]).operands[0].original == "7"


def test_docx_group_and_columns_sum_and_wrong_column_refusal(lib):
    _docx(lib, "report.docx", DOCX)
    versions = lib.ingest()
    result = _run(lib, versions, "report.docx", operation="columns_sum", columns=["Q1", "Q2"], filters=[f("Region", "North")])
    assert result.value == "30.5"
    assert _refused(lib, versions, "report.docx", operation="sum", column="Q9")


def test_a_docx_with_two_identically_headed_tables_is_not_executed(lib):
    document = docx.Document()
    for _ in range(2):
        table = document.add_table(rows=2, cols=2)
        for r, row in enumerate([["Region", "Q1"], ["North", "1"]]):
            for c, value in enumerate(row):
                table.cell(r, c).text = value
        document.add_paragraph("")
    document.save(str(lib.folder / "twin.docx"))
    versions = lib.ingest()
    records = lib.engine.records(versions)
    ids = [t["id"] for r in records.values() if r["identity"]["file_name"] == "twin.docx" for t in r["tables"]]
    assert len(ids) == 2
    with pytest.raises(Refusal):
        lib.engine.execute({"table": ids[0], "operation": "sum", "column": "Q1"}, versions)


# ---- the planner is offered only operations that can answer the question ------------------------------------------------
def test_superlative_questions_are_not_offered_lookup_or_filter():
    from docket.intelligence.tables.query import _offered_operations

    assert _offered_operations("Which month had the highest output?") >= {"max", "group"}
    ops = _offered_operations("Which month had the highest output?")
    assert "lookup" not in ops and "filter" not in ops and "sum" not in ops
    assert _offered_operations("What was the total output in June?") is None
    schema = plan_json_schema(1, operations=ops)
    offered = {o for b in schema["oneOf"] for o in b["properties"]["operation"].get("enum", [])}
    assert offered == {"max", "row_max", "group", "difference", "compare", "extremum_lookup", "none"} & (offered | {"none"})
    assert "lookup" not in offered and "group" in offered


# ---- unauthorized evidence is never read ---------------------------------------------------------------------------------
def test_a_table_outside_the_permitted_versions_is_not_executed(energy):
    lib, versions = energy
    table = _table(lib, versions, "energy.csv")
    with pytest.raises(Refusal):
        lib.engine.execute({"table": table, "operation": "group", "group_by": "Month", "aggregate": "sum", "column": "Output MWh",
                            "pick": "max"}, [])


# ---- a row name written against a figure column moves to the row-name column; nothing else moves -------------------------
def _grid():
    cols = [{"id": "c1", "name": "Ward", "index": 0}, {"id": "c2", "name": "Full year", "index": 1}]
    cell = lambda c, v: {"column_id": c, "text": v, "value": v}  # noqa: E731
    rows = [{"id": f"r{n}", "cells": [cell("c1", w), cell("c2", str(n))], "passages": []} for n, w in enumerate(["All wards", "East"], 1)]
    return {"columns": cols, "rows": rows}


def test_a_row_name_filter_on_a_figure_column_is_moved_to_the_row_name_column():
    from docket.intelligence.tables.query import rebind_row_filters

    table = _grid()
    plan = parse_plan({"table": "t", "operation": "sum", "column": "Full year", "filters": [f("Full year", "All wards")]})
    moved = rebind_row_filters(plan, table)
    assert moved.filters[0].column == "Ward"


def test_a_filter_value_that_the_named_column_really_holds_is_not_moved():
    from docket.intelligence.tables.query import rebind_row_filters

    table = _grid()
    plan = parse_plan({"table": "t", "operation": "sum", "column": "Full year", "filters": [f("Ward", "All wards")]})
    assert rebind_row_filters(plan, table) is plan


def test_a_table_of_another_year_is_not_offered_when_one_of_the_named_year_remains():
    from docket.intelligence.tables import periods
    from docket.intelligence.tables.query import _without_other_years

    found = [(0, "v1", {"id": "a"}, {"id": "ta"}), (1, "v2", {"id": "b"}, {"id": "tb"})]
    original = periods.coverage_year
    try:
        periods.coverage_year = lambda record, table: ["2023"] if record["id"] == "a" else ["2025"]
        assert [x[1] for x in _without_other_years("Q1 plus Q2 2025 revenue?", found)] == ["v2"]
        assert _without_other_years("revenue?", found) == found  # no year named: nothing dropped
        periods.coverage_year = lambda record, table: ["2023"]
        assert _without_other_years("revenue in 2025?", found) == found  # nothing would remain: kept
    finally:
        periods.coverage_year = original


# ---- direction of a change, and a guessed figure on a side -------------------------------------------------------------------
def _pair(first, second, a="Q1", b="Q4"):
    return parse_plan({"table": "t", "operation": "difference",
                       "left": {"filters": [f("Ward", "All wards")], "column": first},
                       "right": {"filters": [f("Ward", "All wards")], "column": second}})


@pytest.mark.parametrize(("question", "first", "second", "refused"), [
    ("How did admissions change between Q1 and Q4?", "Q1", "Q4", True),    # Q1 minus Q4 is the wrong way round
    ("How did admissions change between Q1 and Q4?", "Q4", "Q1", False),
    ("By how much did admissions increase from Q1 to Q4?", "Q1", "Q4", True),
    ("What is the difference between Q1 and Q4 admissions?", "Q1", "Q4", False),  # symmetric wording: nothing asserted
    ("How much higher were Q1 admissions than Q4?", "Q1", "Q4", False),
])
def test_a_change_between_two_periods_is_the_later_minus_the_earlier(question, first, second, refused):
    from docket.intelligence.tables.question import check_change_direction

    if refused:
        with pytest.raises(Refusal):
            check_change_direction(_pair(first, second), question)
    else:
        check_change_direction(_pair(first, second), question)


def test_a_side_that_filters_on_the_column_it_reads_by_a_value_the_question_does_not_state_is_cleaned():
    from docket.intelligence.tables.question import normalize_plan

    plan = parse_plan({"table": "t", "operation": "difference",
                       "left": {"filters": [f("Ward", "All wards"), f("Q4", "1303")], "column": "Q4"},
                       "right": {"filters": [f("Ward", "All wards"), f("Q1", "1419")], "column": "Q1"}})
    cleaned, dropped = normalize_plan(plan, "How did admissions change between Q1 and Q4?")
    assert [x.column for x in cleaned.left.filters] == ["Ward"] and len(dropped) == 2
    # a side whose only condition is the guess is left as it is (the grounding check then refuses it)
    only = parse_plan({"table": "t", "operation": "difference", "left": {"filters": [f("Q4", "1303")], "column": "Q4"},
                       "right": {"filters": [f("Q1", "1419")], "column": "Q1"}})
    assert normalize_plan(only, "How did admissions change between Q1 and Q4?")[1] == []


def test_a_change_is_oriented_by_the_questions_own_order_and_the_swap_is_recorded():
    from docket.intelligence.tables.question import orient_change

    swapped, note = orient_change(_pair("Q1", "Q4"), "How did admissions change between Q1 and Q4?")
    assert swapped.left.column == "Q4" and swapped.right.column == "Q1" and note["action"].startswith("difference_sides")
    kept, none = orient_change(_pair("Q4", "Q1"), "How did admissions change between Q1 and Q4?")
    assert kept.left.column == "Q4" and none is None
    same, none = orient_change(_pair("Q1", "Q4"), "What is the difference between Q1 and Q4?")
    assert same.left.column == "Q1" and none is None


def test_a_grouped_aggregate_over_a_label_printed_once_per_site_takes_every_such_row(energy):
    lib, versions = energy
    result = _run(lib, versions, "energy.csv", operation="group", group_by="Site", aggregate="sum", column="Output MWh",
                  filters=[{"column": "Month", "op": "in", "values": ["2025-06", "2025-07"]}], pick="max")
    assert result.value == "410.75" and result.groups[0]["group"] == "South"
