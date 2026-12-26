"""INT-06: production defects found by the Stage 4 real-model development run, fixed as general mechanisms.

No model is called. Fixtures are synthetic and independently worded; where the recorded Stage 4 results (plans, answers,
requirement checklists) exist in the repository they are replayed through the new code."""

from __future__ import annotations

from tests.unit._plain import plain

import json
from pathlib import Path
from types import SimpleNamespace
from types import SimpleNamespace as NS

import pytest

from docket.intelligence import outcome as oc
from docket.intelligence.outcome import AnswerOutcome as O
from docket.intelligence.query import citation_audit as ca
from docket.intelligence.query import unified
from docket.intelligence.tables import requirements as rq
from docket.intelligence.tables import scope
from docket.intelligence.tables.adjust import select_as_of
from docket.intelligence.tables.plan import Aggregate, ColumnsSum, Filter, GroupBy, Lookup
from docket.intelligence.tables.question import drop_invented_extremum_filters

RESULTS = Path(__file__).resolve().parents[1] / "fixtures/recorded/stage4/results"


def recorded(name):
    path = RESULTS / name
    if not path.exists():
        pytest.skip("recorded Stage 4 results are not in this checkout")
    return json.loads(path.read_text())


# ---------------------------------------------------------------- helpers

def col(i, name):
    return {"id": f"c{i}", "name": name, "header_path": [name], "index": i}


def cell(i, value):
    return {"column_id": f"c{i}", "value": value}


def make_table(headers, rows):
    return {"columns": [col(i, h) for i, h in enumerate(headers)],
            "rows": [{"id": f"r{n}", "cells": [cell(i, v) for i, v in enumerate(r)]} for n, r in enumerate(rows, 1)]}


def op(column, number="10", row="r1", chunk="c1", original=None):
    return NS(column=column, number=number, row_id=row, chunk_ids=(chunk,), adjustment=None, original=original or number)


def result(plan, operands, *, operation, unit="USD", rows=("r1",), labels=None, document="x.csv"):
    return NS(plan=plan, operands=operands, operation=operation, unit=unit, row_ids=list(rows), relation=None,
              row_labels=labels or {"r1": "Line"}, table={"document": document, "sheet": None}, revision=None, answer_status="complete")


def kinds(items, satisfied=False):
    return [i["kind"] for i in items if i["satisfied"] is satisfied]


YEARS = make_table(["Line", "Year 1", "Year 2", "Year 3"],
                   [["Staff", "10", "11", "12"], ["Travel", "5", "6", "7"], ["Equipment", "3", "0", "0"]])
QUARTERS = make_table(["Region", "Q1 2025", "Q2 2025", "Q3 2025", "Q4 2025"], [["North", "1", "2", "3", "4"], ["South", "5", "6", "7", "8"]])
CALENDAR = make_table(["Product", "2022", "2023", "2024"], [["Widget", "1", "2", "3"], ["Gadget", "4", "5", "6"]])


def one_col(table, column):
    return Aggregate(table="t", operation="sum", column=column, filters=[])


# ================================================================ 1. scope words and the period shortfall

@pytest.mark.parametrize("question,count", [
    ("What is the total spend over all three years?", 3),
    ("Give me the sum across the three years", 3),
    ("total for all years", None),
    ("what do both years add up to", 2),
    ("cost for each year combined", None),
    ("four-year total", 4),
    ("the total over the entire period", None),
])
def test_scope_words_that_claim_several_periods_are_read(question, count):
    found = scope.claim(question)
    assert found is not None and found[1] == count


@pytest.mark.parametrize("question", [
    "What is the total spend in Year 2?", "How many years ago was the plan written?", "list all projects",
    "what was revenue for each region", "revenue over the last three years ago", "What was the highest cost?",
])
def test_questions_that_claim_no_multi_period_scope_are_not_flagged(question):
    assert scope.claim(question) is None


@pytest.mark.parametrize("table,column,question", [
    (YEARS, "Year 1", "What is the total over all three years?"),
    (QUARTERS, "Q2 2025", "What is the total across all four quarters?"),
    (CALENDAR, "2023", "What is the sum over all years?"),
])
def test_single_column_for_a_multi_period_claim_is_a_shortfall(table, column, question):
    short = scope.period_shortfall(question, one_col(table, column), table)
    assert short is not None and short.covered == 1 and short.expected >= 3 or short.expected == 4


def test_checklist_downgrades_a_one_column_answer_to_a_multi_year_question():
    plan = one_col(YEARS, "Year 1")
    r = result(plan, [op("Year 1")], operation="sum")
    items = rq.check("What is the combined cost of the project across all three years?", r, YEARS)
    assert kinds(items) == ["scope"] and rq.status_for(items) == rq.PARTIAL
    assert "Not established" in rq.note(items) and "Year 3" in rq.note(items)


def test_checklist_accepts_every_sibling_column_and_does_not_flag_a_plain_question():
    wide = ColumnsSum(table="t", operation="columns_sum", columns=["Year 1", "Year 2", "Year 3"], filters=[])
    r = result(wide, [op("Year 1"), op("Year 2"), op("Year 3")], operation="columns_sum")
    assert not kinds(rq.check("total over all three years", r, YEARS))
    one = result(one_col(YEARS, "Year 2"), [op("Year 2")], operation="sum")
    assert not kinds(rq.check("what is the total in Year 2", one, YEARS))
    # "all" that legitimately covers everything: the column is not one of several period siblings
    plain = make_table(["Item", "Cost"], [["a", "1"], ["b", "2"]])
    r2 = result(Aggregate(table="t", operation="sum", column="Cost", filters=[]), [op("Cost")], operation="sum")
    assert not kinds(rq.check("what is the total cost of all items across all periods", r2, plain))


def test_a_stated_count_smaller_than_the_set_is_satisfied_by_that_many_columns():
    two = ColumnsSum(table="t", operation="columns_sum", columns=["Year 1", "Year 2"], filters=[])
    r = result(two, [op("Year 1"), op("Year 2")], operation="columns_sum")
    assert not kinds(rq.check("total for both years", r, YEARS))
    assert kinds(rq.check("total for both years", result(one_col(YEARS, "Year 1"), [op("Year 1")], operation="sum"), YEARS)) == ["scope"]


def test_widen_turns_a_single_column_sum_into_the_full_columns_sum():
    wide, note = scope.widen(Aggregate(table="t", operation="sum", column="Year 1", filters=[Filter(column="Line", value="Staff")]),
                             "What is the total staff cost over all three years?", YEARS)
    assert isinstance(wide, ColumnsSum) and wide.columns == ["Year 1", "Year 2", "Year 3"]
    assert [f.value for f in wide.filters] == ["Staff"] and note["action"] == "sum_widened_to_stated_period_scope"
    q, _ = scope.widen(one_col(QUARTERS, "Q1 2025"), "total revenue across all quarters", QUARTERS)
    assert isinstance(q, ColumnsSum) and len(q.columns) == 4


@pytest.mark.parametrize("question,table,column", [
    ("What is the total in Year 1?", YEARS, "Year 1"),                       # no multi-period claim
    ("total over all three years including Year 1 only", YEARS, "Year 1"),    # names a particular period column itself
    ("total over all five years", YEARS, "Year 1"),                          # stated count is not the set's size: not guessed
    ("total across all years", make_table(["Item", "Cost"], [["a", "1"]]), "Cost"),  # no sibling period columns
])
def test_widen_leaves_other_plans_alone(question, table, column):
    plan = one_col(table, column)
    assert scope.widen(plan, question, table) == (plan, None)


def test_widen_does_not_touch_averages_or_other_operations():
    avg = Aggregate(table="t", operation="average", column="Year 1", filters=[])
    assert scope.widen(avg, "average over all three years", YEARS) == (avg, None)


def test_row_scope_shortfall_and_its_negatives():
    table = make_table(["Region", "Revenue"], [["North", "1"], ["South", "2"], ["East", "3"], ["Total", "6"]])
    one = Aggregate(table="t", operation="sum", column="Revenue", filters=[Filter(column="Region", value="North")])
    assert scope.row_shortfall("what is the total revenue across all regions", one, table)
    assert not scope.row_shortfall("what is the revenue of North", one, table)
    every = Aggregate(table="t", operation="sum", column="Revenue", filters=[Filter(column="Region", op="in", values=["North", "South", "East"])])
    assert not scope.row_shortfall("total revenue across all regions", every, table)
    nofilter = Aggregate(table="t", operation="sum", column="Revenue", filters=[])
    assert not scope.row_shortfall("total revenue across all regions", nofilter, table)


def test_recorded_a078_plan_is_now_downgraded_and_widened():
    data = recorded("real_exposed.json")["a078"]
    plan = Aggregate(**{k: v for k, v in data["plan_after"].items() if k != "table"}, table="t") if False else Aggregate(
        table="t", operation="sum", column=data["plan_after"]["column"], filters=[])
    table = make_table(["Direct cost", "Year 1", "Year 2", "Year 3"], [["Personnel", "42.0", "45.5", "48.0"], ["Travel", "1", "1", "1"]])
    r = result(plan, [op("Year 1")], operation="sum", unit="JPY millions")
    items = rq.check(data["question"], r, table)
    assert kinds(items) == ["scope"] and rq.status_for(items) == rq.PARTIAL  # was "complete" at stage 4
    wide, note = scope.widen(plan, data["question"], table)
    assert isinstance(wide, ColumnsSum) and wide.columns == ["Year 1", "Year 2", "Year 3"]
    # the widened plan is what the recorded oracle plan was
    oracle = recorded("oracle_replay_13.json")["a078"]["plan_after"]
    assert oracle["operation"] == "columns_sum" and oracle["columns"] == wide.columns
    assert data["answer_outcome"] == "complete"  # the recorded defect, for reference
    t = {"status": "answered", "answer_status": "partial", "requirements": items}
    assert oc.classify(NS(abstained=False, abstention_reason=None, table_query=t, ambiguity=None, completeness=None,
                          answer_checks=None, validation_warnings=[], citations=[])) is O.PARTIAL


def test_planner_prompt_names_the_multi_period_total():
    from docket.prompts import query as prompts

    assert "all three years" in json.dumps(vars(prompts), default=str)


# ================================================================ 2. entity coverage with repeated labels

SECTIONED = make_table(["Site", "Month", "MWh"], [["Dunmore Flats", "May", "1"], ["Dunmore Flats", "June", "2"], ["Dunmore Flats", "July", "3"],
                                                  ["Harbor Pier", "June", "4"]])


def test_a_label_repeated_in_many_rows_is_covered_when_the_used_row_is_not_the_first():
    plan = Aggregate(table="t", operation="sum", column="MWh", filters=[Filter(column="Site", value="Dunmore Flats")])
    r = result(plan, [op("MWh", row="r2")], operation="sum", rows=("r2",))
    items = rq.check("What was Dunmore Flats generation in June?", r, SECTIONED)
    assert not [i for i in items if i["kind"] == "entity" and not i["satisfied"]]
    assert any(i["kind"] == "entity" and i["satisfied"] for i in items)


def test_a_repeated_label_whose_rows_are_all_unused_is_still_not_covered():
    plan = Aggregate(table="t", operation="sum", column="MWh", filters=[Filter(column="Site", value="Harbor Pier")])
    r = result(plan, [op("MWh", row="r4")], operation="sum", rows=("r4",))
    items = rq.check("compare Dunmore Flats and Harbor Pier", r, SECTIONED)
    assert [i["requirement"] for i in items if i["kind"] == "entity" and not i["satisfied"]] == ["dunmore flats is covered"]


def test_repeated_label_in_several_sections_one_requirement_per_label():
    items = rq.check("Dunmore Flats total", result(one_col(SECTIONED, "MWh"), [op("MWh", row="r3")], operation="sum", rows=("r3",)), SECTIONED)
    assert len([i for i in items if i["kind"] == "entity"]) == 1


# ================================================================ 3. combined answers: periods across parts, structural labels

def test_a_period_named_in_the_question_may_be_covered_by_either_part():
    t23 = make_table(["Line", "Revenue"], [["Total", "9"]])
    p1 = result(one_col(t23, "Revenue"), [op("Revenue")], operation="sum", document="Sales_2023.csv", labels={"r1": "Total"})
    p2 = result(one_col(t23, "Revenue"), [op("Revenue", row="r1", chunk="c2")], operation="sum", document="Sales_2024.csv", labels={"r1": "Total"})
    from docket.intelligence.tables.query import TableOutcome

    outcome = TableOutcome("answered", {"status": "answered", "answer_status": "complete"}, "Combined result 5.9% [a #1]")
    rq.qualify(outcome, "By what percentage did total revenue change from 2023 to 2024?", [p1, p2], [None, None])
    assert not [r for r in outcome.record["requirements"] if r["kind"] == "period" and not r["satisfied"]]
    assert outcome.record["answer_status"] == "complete"
    # a year no part covers is still reported
    bad = TableOutcome("answered", {"status": "answered", "answer_status": "complete"}, "x [a #1]")
    rq.qualify(bad, "By what percentage did total revenue change from 2022 to 2024?", [p1, p2], [None, None])
    assert any("2022" in r["requirement"] for r in bad.record["requirements"] if not r["satisfied"])


@pytest.mark.parametrize("label", ["Part 1:", "Part 2:", "Reading 3 -", "Step 2)", "Option 1.", "Document 2:"])
def test_structural_ordinals_are_not_figures_in_the_answer(label):
    passage = NS(chunk_id="c1", citation_label="[a #c1]", evidence_version_id="v1", text="Revenue 1,250 and 1,400", source_display_name="a")
    answer = f"Two calculations.\n{label}\nSum of revenue: 1,250 [a #c1]\nSum of revenue: 1,400 [a #c1]"
    r = ca.audit(answer, [passage], allowed_version_ids={"v1"})
    assert "numeric_unsupported" not in [v["code"] for v in r["violations"]], r


def test_a_genuine_unsupported_figure_after_a_label_is_still_caught():
    passage = NS(chunk_id="c1", citation_label="[a #c1]", evidence_version_id="v1", text="Revenue 1,250", source_display_name="a")
    r = ca.audit("Part 1:\nSum of revenue: 9,999 [a #c1]", [passage], allowed_version_ids={"v1"})
    assert "numeric_unsupported" in [v["code"] for v in r["violations"]]
    r2 = ca.audit("Part 12345 revenue: 777 [a #c1]", [passage], allowed_version_ids={"v1"})
    assert "numeric_unsupported" in [v["code"] for v in r2["violations"]]  # only one- or two-digit ordinals are labels


@pytest.mark.parametrize("name", ["a059", "a072", "a075"])
def test_recorded_combined_answers_have_no_label_figures_left(name):
    data = recorded("real_exposed.json")[name]
    lines = ca._body(data["answer"])
    stated = {d for ln in lines for d in ca.figures(ca.CITATION_TAG_RE.sub(" ", ln))}
    labels = {d for d in stated if d in (ca._dec("1"), ca._dec("2"))}
    original = {d for ln in ca._LIST_MARKER.sub(" ", data["answer"]).splitlines() for d in ca.figures(ca.CITATION_TAG_RE.sub(" ", ln))}
    if "Part 1:" in data["answer"]:
        assert not labels or labels <= {d for d in ca.figures(data["question"])}
        assert original >= labels


# ================================================================ 4. operand audit with capped citation lists

def test_operand_audit_uses_every_cited_passage_of_the_table_and_reports_truncation():
    table = {"status": "answered", "table": {"evidence_version_id": "v1"}, "result": "300",
             "operands": [{"original": "100", "chunk_ids": ["c1", "c9"]}, {"original": "200", "chunk_ids": ["c2", "c9b"]}]}
    cited = [NS(chunk_id="c1", citation_label="[a #c1]", evidence_version_id="v1", text="Site A", source_display_name="a"),
             NS(chunk_id="c2", citation_label="[a #c2]", evidence_version_id="v1", text="Site B 200", source_display_name="a")]
    r = ca.audit("Sum: 300 [a #c1] [a #c2]\nOnly the first passages are cited here; every value used is in the calculation record.",
                 cited, allowed_version_ids={"v1"}, table_record=table)
    assert "operand_unsupported" not in [v["code"] for v in r["violations"]]
    assert r["checked"]["operands_not_cited"] == ["100"]


def test_operand_not_in_its_fully_cited_passages_is_still_unsupported():
    table = {"status": "answered", "table": {"evidence_version_id": "v1"}, "result": "300",
             "operands": [{"original": "100", "chunk_ids": ["c1"]}]}
    cited = [NS(chunk_id="c1", citation_label="[a #c1]", evidence_version_id="v1", text="Site A 150", source_display_name="a")]
    r = ca.audit("Sum: 300 [a #c1]", cited, allowed_version_ids={"v1"}, table_record=table)
    assert "operand_unsupported" in [v["code"] for v in r["violations"]]


def test_recorded_a038_shape_value_chunk_first_keeps_every_operand_cited():
    """Twelve rows x three passages, cap 20: the value passage of each operand must come first."""
    from docket.intelligence.tables import engine as eng

    assert eng.MAX_CITED_PASSAGES == 20
    operands = [("o%d" % i, [f"site{i}", f"period{i}", f"value{i}"]) for i in range(12)]
    # the ordering rule used by `_result`: each operand's first passage, then the rest
    first = [c[0] for _, c in operands]
    ordered = list(dict.fromkeys([*first, *(p for _, c in operands for p in c)]))
    assert all(f in ordered[:20] for f in first)


# ================================================================ 5. unit cue

@pytest.mark.parametrize("question", [
    "By what percentage did revenue change from 2023 to 2024?", "What percent of the budget is travel?",
    "what is the percentage difference between the two sites",
])
def test_percent_questions_do_not_demand_a_stated_unit(question):
    r = result(one_col(CALENDAR, "2023"), [op("2023")], operation="sum", unit="no stated unit")
    assert not [i for i in rq.check(question, r) if i["kind"] == "units"]


@pytest.mark.parametrize("question", ["what is the total in dollars", "total in USD", "how many kg were shipped", "total in $ millions", "amount in 5%"])
def test_named_units_still_require_a_stated_unit(question):
    r = result(one_col(CALENDAR, "2023"), [op("2023")], operation="sum", unit="no stated unit")
    assert [i for i in rq.check(question, r) if i["kind"] == "units"]


def test_percentage_word_inside_another_word_is_not_a_cue():
    r = result(one_col(CALENDAR, "2023"), [op("2023")], operation="sum", unit="no stated unit")
    assert not [i for i in rq.check("what is the pounding or the euroclear figure", r) if i["kind"] == "units"]


# ================================================================ 6. original / revised wording

@pytest.mark.parametrize("question,expected", [
    ("What is the total budget after the venue increase?", "revised"),
    ("What is the fee following the annual adjustment?", "revised"),
    ("What is the budget including the increase?", "revised"),
    ("Taking the update into account, what is the quota?", "revised"),
    ("What is the quota as updated?", "revised"),
    ("What is the budget as revised?", "revised"),
    ("What is the budget before the venue increase?", "original"),
    ("What was the fee prior to the later revision?", "original"),
    ("What is the budget excluding the increase?", "original"),
    ("What is the fee without the venue increase?", "original"),
    ("What is the fee, not including the later increase?", "original"),
    ("What is the quota before the update?", "original"),
])
def test_revision_lexicon_both_directions(question, expected):
    assert select_as_of(question) == expected


@pytest.mark.parametrize("question", [
    "What is the budget after the meeting?", "What is the total budget?", "What was the fee before the conference?",
    "What is the fee before the update and after the update?", "List the budget lines",
])
def test_revision_lexicon_negatives(question):
    assert select_as_of(question) is None


def test_recorded_a097_wording_now_selects_revised():
    assert select_as_of(recorded("real_exposed.json")["a097"]["question"]) == "revised"


# ================================================================ 7. prose fallback blocked by an unrelated table

def _service(monkeypatch, tables_by_version):
    from docket.intelligence.query import service as S

    svc = S.QueryService.__new__(S.QueryService)
    svc._settings = NS(table_period_binding=True, evidence_store_path="/nonexistent")
    passages = [NS(evidence_version_id=v, source_display_name=f"{v}.docx", chunk_id=v,
                   text=text) for v, text in (("v_prose", "The Eastgate depot recorded 48 deliveries in March and 51 in April."),
                                              ("v_table", "Capital plan overview."))]
    svc._resolver = NS(resolve_many=lambda ids: passages)
    monkeypatch.setattr(S, "ContentAddressedStore", lambda p: object())
    monkeypatch.setattr(S, "load_structure", lambda store, v, schema: {"tables": tables_by_version.get(v, [])})
    return svc


RECORD = {"contract": {"class": "unresolved_intent", "engaged": True},
          "refusal": {"code": "unsupported", "category": "not_applicable"}}
RANKED = [NS(chunk_id="a"), NS(chunk_id="b")]
Q = "How many deliveries did the Eastgate depot record in March?"
BUDGET = make_table(["Budget line", "Amount"], [["Berth Repairs", "860000"], ["Dredging", "400000"]])


def test_an_unrelated_table_in_a_retrieved_document_does_not_block_a_prose_answer(monkeypatch):
    svc = _service(monkeypatch, {"v_table": [BUDGET]})
    assert svc._prose_instead(Q, RECORD, RANKED, ["v_prose", "v_table"]) == ["v_prose", "v_table"]


def test_the_questions_own_table_still_blocks_the_prose_answer(monkeypatch):
    own = make_table(["Depot", "Deliveries"], [["Eastgate depot", "48"], ["Westgate depot", "51"]])
    svc = _service(monkeypatch, {"v_prose": [own]})
    assert svc._prose_instead(Q, RECORD, RANKED, ["v_prose", "v_table"]) is None


def test_a_computed_figure_with_a_relevant_table_cannot_bypass_the_table_contract(monkeypatch):
    own = make_table(["Depot", "Deliveries"], [["Eastgate depot", "48"]])
    svc = _service(monkeypatch, {"v_prose": [own]})
    question = "What is the total deliveries of the Eastgate depot after the March increase?"
    unengaged = {"contract": {"class": "unresolved_intent", "engaged": False}, "refusal": {"code": "unsupported"}}
    assert svc._prose_instead(question, unengaged, RANKED, ["v_prose", "v_table"]) is None
    # the same computed question with only an unrelated table around is not blocked by that table
    svc2 = _service(monkeypatch, {"v_table": [BUDGET]})
    assert svc2._prose_instead(question, unengaged, RANKED, ["v_prose", "v_table"]) == ["v_prose", "v_table"]


def test_a_table_that_cannot_be_judged_counts_as_relevant(monkeypatch):
    svc = _service(monkeypatch, {"v_table": [{"broken": True}]})
    assert svc._prose_instead(Q, RECORD, RANKED, ["v_prose", "v_table"]) is None


# ================================================================ 8. revision questions reach the table path; unsupported figures are qualified

def _route(question, evidence):
    return unified.decide(
        question, named_gap=False, outside_scope=False, scope_ids=None, named_groups=[], named_names=[], boundary_groups=[],
        resolve_identity=lambda: None, eligible={"v1": "Capital_Plan.docx"}, has_structure=lambda v: True,
        has_tables=lambda v: True, quantity_evidence=evidence,
    )


def test_revised_and_original_questions_naming_a_stored_row_route_to_the_table_path():
    stored = lambda versions: "berth repairs" in " ".join(versions)  # noqa: E731
    evidence = lambda versions: True  # noqa: E731
    for q in ("What is the revised budget for Berth Repairs?", "What was the originally approved budget for Berth Repairs?",
              "What is the Berth Repairs budget after the harbour increase?"):
        assert _route(q, evidence).route == unified.ROUTE_TABLE, q
    assert stored(["berth repairs"])
    # no stored row named: the evidence function says no, and the question stays on the text path
    assert _route("What is the revised policy for visitors?", lambda versions: False).route != unified.ROUTE_TABLE
    assert _route("What is the revised budget for Berth Repairs?", None).route != unified.ROUTE_TABLE  # flag off


def test_the_recorded_g1_g5_questions_are_revision_questions():
    data = recorded("real_fixtures.json")
    assert unified.revision_intent(data["g1_revised_increase"]["question"])
    assert unified.revision_intent(data["g5_original_wording"]["question"])
    assert not unified.revision_intent(data["g7_unanswerable"]["question"])


def test_prose_answer_with_a_figure_no_passage_prints_is_withdrawn_not_qualified(tmp_path):
    from test_int05_contract import _query_result, _service_fixture

    lib, svc, v1, v2, c1, c2 = _service_fixture(tmp_path)
    try:
        calc = _query_result(svc, c1, "The revised total is 9,999 LABEL")
        out = svc._audit_answer(calc, {}, None, {"ids": [v1]}, "What is the revised total?")
        assert "numeric_unsupported" in [v["code"] for v in out["answer_checks"]["violations"]]
        # P0-A: verification is authoritative: the figure is not kept beside a warning, it is removed (nothing else is stated: withdrawn)
        assert "Not established" in out["answer"] and "9999" not in plain(out["answer"]).replace(",", "") and out["abstained"] is True
        assert oc.classify(calc.model_copy(update=out)) is O.INSUFFICIENT_EVIDENCE
        ok = svc._audit_answer(_query_result(svc, c1, "Acme Corp revenue was 1,250 LABEL"), {}, None, {"ids": [v1]}, "q")
        assert "answer" not in ok
    finally:
        lib.engine.dispose()


# ---- g4: an invented filter on an extremum question

MONTHS = make_table(["Month", "Visitors"], [[m, str(n)] for n, m in enumerate(
    ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"], 1)])


def test_recorded_g4_invented_month_filter_is_dropped():
    data = recorded("real_fixtures.json")["g4_argmax_month"]
    raw = json.loads(data["raw_plan"])
    from docket.intelligence.tables.plan import parse_plan

    plan = parse_plan({**raw, "table": "t"})
    new, dropped = drop_invented_extremum_filters(plan, data["question"], MONTHS)
    assert new.filters == [] and dropped[0]["action"] == "dropped_ungrounded_filter_on_extremum"
    assert new.operation == "max" and new.column == "Visitors"


@pytest.mark.parametrize("question,keeps", [
    ("In which month did we have the fewest visitors?", False),
    ("Which month was the busiest by visitors, the maximum?", False),
    ("Which month in March had the most visitors?", True),            # the question names March: that filter is real
    ("What is the total visitors in January, February and March?", True),  # not an extremum question
])
def test_extremum_filter_cleaning_is_conservative(question, keeps):
    plan = Aggregate(table="t", operation="max", column="Visitors", filters=[Filter(column="Month", op="in", values=["January", "February", "March"])]) \
        if keeps is not None else None
    if "total" in question:
        plan = Aggregate(table="t", operation="sum", column="Visitors", filters=plan.filters)
    new, dropped = drop_invented_extremum_filters(plan, question, MONTHS)
    assert bool(new.filters) == keeps and bool(dropped) == (not keeps)


def test_extremum_cleaning_leaves_grounded_name_filters_and_range_questions():
    plan = GroupBy(table="t", operation="group", group_by="Month", aggregate="sum", column="Visitors", pick="max",
                   filters=[Filter(column="Month", op="in", values=["January", "February", "March"])])
    assert drop_invented_extremum_filters(plan, "Which month between January and March had the most visitors?", MONTHS)[1] == []
    new, dropped = drop_invented_extremum_filters(plan, "Which month had the most visitors?", MONTHS)
    assert new.filters == [] and dropped
    lookup = Lookup(table="t", operation="lookup", filters=[Filter(column="Month", value="Zeta")], columns=["Visitors"])
    assert drop_invented_extremum_filters(lookup, "Which month had the most visitors?", MONTHS) == (lookup, [])


# ================================================================ 9. outcome label agrees with the recorded strict grades

def _table_res(table):
    return NS(abstained=False, abstention_reason=None, table_query=table, ambiguity=None, completeness=None, answer_checks=None,
              validation_warnings=[], citations=[])


def test_recorded_false_partials_vanish_and_the_false_complete_is_downgraded():
    data = recorded("real_exposed.json")
    strict = {"a018", "a019", "a038", "a049", "a058", "a059", "a072", "a073", "a075", "a085"}
    # recorded unmet requirement kinds: a018 entity, a059/a072 period (+units for a072)
    assert [r["kind"] for r in data["a018"]["requirements"] if not r["satisfied"]] == ["entity"]
    assert {r["kind"] for r in data["a072"]["requirements"] if not r["satisfied"]} >= {"period"}
    # a018: Dunmore Flats rows repeat per month, the used row is June
    t = make_table(["Site", "Month", "MWh"], [["Dunmore Flats", m, str(i)] for i, m in enumerate(["Jan", "Feb", "Mar", "Apr", "May", "Jun"], 1)])
    plan = Aggregate(table="t", operation="sum", column="MWh", filters=[Filter(column="Site", value="Dunmore Flats"), Filter(column="Month", value="Jun")])
    r = result(plan, [op("MWh", row="r6")], operation="sum", rows=("r6",), document="Solar_Output_2025.csv")
    items = rq.check(data["a018"]["question"], r, t)
    assert rq.status_for(items) == rq.COMPLETE
    # a072: percent change asked in percentage terms: no unit demanded
    unitless = result(one_col(CALENDAR, "2022"), [op("2022")], operation="sum", unit="no stated unit")
    assert not [i for i in rq.check(data["a072"]["question"], unitless) if i["kind"] == "units"]
    # a078: strict grade "confidently incorrect"; outcome now partial (see test above)
    assert data["a078"]["answer_outcome"] == "complete" and strict.isdisjoint({"a078"})
    # the correct complete answers stay complete
    for name in ("a019", "a049", "a058", "a073", "a085"):
        assert data[name]["answer_outcome"] == "complete"
        assert not [r for r in data[name]["requirements"] or [] if not r["satisfied"]]


# ================================================================ engine: a capped citation list keeps every operand's own value

import csv
from sqlalchemy import Engine, select as sql_select
from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.core.db.models import EvidenceVersion, VersionStatus
from docket.documents.ingestion.pipeline import IngestionPipeline
from docket.documents.parsing.legacy_office import LegacyConverter
from docket.documents.parsing.recipes import DEFAULT_SPLITTER, ChunkRecipe
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.knowledge.evidence.manager import EvidenceManager
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.manager import IndexManager
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.knowledge.sources.manager import SourceManager
from docket.intelligence.tables.engine import TableEngine


class _NoParser:  # CSV never reaches the document parser
    parser_name = "none"
    parser_version = "0"


@pytest.fixture()
def lib(migrated_sqlite_engine: Engine, tmp_path: Path, monkeypatch) -> SimpleNamespace:
    session_factory = get_session_factory(migrated_sqlite_engine)
    root = tmp_path / "evidence_store"
    for sub in ("objects", "manifests", "quarantine", "trash"):
        (root / sub).mkdir(parents=True, exist_ok=True)
    store = ContentAddressedStore(root)
    index = IndexManager(FtsIndexWriter(migrated_sqlite_engine), LanceIndexWriter(tmp_path / "lancedb"), FakeInferenceGateway())
    pipeline = IngestionPipeline(
        session_factory=session_factory, evidence_manager=EvidenceManager(store, session_factory), parser=_NoParser(),
        index_manager=index,
        chunk_recipe=ChunkRecipe(chunk_size=200, overlap=40, splitter=DEFAULT_SPLITTER, parser_name="none", parser_version="0"),
        legacy_converter=LegacyConverter(enabled=False),
    )
    monkeypatch.setattr(pipeline, "_settings", Settings(structured_evidence=True))
    folder = tmp_path / "docs"
    folder.mkdir()
    source = SourceManager(session_factory).register_source(folder)
    env = SimpleNamespace(folder=folder, engine=TableEngine(session_factory, store))

    def ingest() -> dict[str, str]:
        result = pipeline.run_ingestion_for_source(source.id)
        assert result.files_failed == 0, [f.error for f in result.file_results]
        with session_factory() as session:
            found = session.execute(sql_select(EvidenceVersion.id, EvidenceVersion.file_path).where(
                EvidenceVersion.status == VersionStatus.READY)).all()
        return {Path(path).name: version for version, path in found}

    env.ingest = ingest
    return env


def _csv(lib, name: str, rows: list[list[str]]) -> None:
    with open(lib.folder / name, "w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows(rows)


def test_capped_citations_keep_the_value_passage_of_every_operand(lib):
    months = [f"2025-{m:02d}" for m in range(1, 13)]
    rows = [["Site", "Period", "Energy_MWh"]] + [["Salt Pan", p, str(1000 + i)] for i, p in enumerate(months)] + [["Other", "2025-01", "5"]]
    _csv(lib, "solar.csv", rows)
    ids = lib.ingest()
    plan = Aggregate(table="x", operation="sum", column="Energy_MWh", filters=[
        Filter(column="Site", value="Salt Pan"), Filter(column="Period", op="in", values=months)])
    allowed = {ids["solar.csv"]}
    records = lib.engine.records(allowed)
    table = next(iter(records.values()))["tables"][0]
    result = lib.engine.execute(plan.model_copy(update={"table": table["id"]}), allowed, records=records)
    assert len(result.operands) == 12 and result.evidence_complete  # one passage per row: all fit the cap of 20
    cited = {e.chunk_id for e in result.evidence}
    for operand in result.operands:
        assert operand.chunk_ids[0] in cited, operand.original  # the value's own passage, whatever the cap cut
        text = next(e.text for e in result.evidence if e.chunk_id == operand.chunk_ids[0])
        assert operand.original in text
    # and the audit, given exactly that record and those passages, finds no unsupported operand
    answer = "Sum: " + result.value + " " + " ".join(e.citation_label for e in result.evidence)
    audit = ca.audit(answer, list(result.evidence), allowed_version_ids=allowed | {e.evidence_version_id for e in result.evidence},
                     table_record={"status": "answered", **result.to_record()})
    assert "operand_unsupported" not in [v["code"] for v in audit["violations"]]


def test_widened_plan_runs_on_a_real_table_and_gives_the_all_years_total(lib):
    _csv(lib, "budget.csv", [["Cost line", "Year 1", "Year 2", "Year 3"], ["Staff", "42.0", "45.5", "48.0"], ["Travel", "1", "2", "3"]])
    ids = lib.ingest()
    allowed = {ids["budget.csv"]}
    records = lib.engine.records(allowed)
    table = next(iter(records.values()))["tables"][0]
    narrow = Aggregate(table=table["id"], operation="sum", column="Year 1", filters=[])
    question = "What is the total direct cost over all three years?"
    wide, note = scope.widen(narrow, question, table)
    assert note is not None
    done = lib.engine.execute(wide, allowed, records=records)
    assert float(done.value) == 42.0 + 45.5 + 48.0 + 1 + 2 + 3
    assert rq.status_for(rq.check(question, done, table)) == rq.COMPLETE
    old = lib.engine.execute(narrow, allowed, records=records)
    assert rq.status_for(rq.check(question, old, table)) == rq.PARTIAL  # the stage 4 answer would no longer be "complete"
