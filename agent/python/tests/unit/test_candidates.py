"""Bottom-up candidate programs (`intelligence/tables/candidates.py`): constraint extraction, generation, selection and the
drop-in engine. Part A uses hand-built in-memory records (no database); part B ingests a small CSV.

Expected figures are worked out in the comments, not by the code under test.
"""

from __future__ import annotations

from tests.unit._plain import plain

import csv
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import Engine, select as sql_select

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.core.db.models import EvidenceVersion, VersionStatus
from docket.knowledge.evidence.manager import EvidenceManager
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.manager import IndexManager
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.documents.parsing.legacy_office import LegacyConverter
from docket.documents.parsing.recipes import DEFAULT_SPLITTER, ChunkRecipe
from docket.documents.ingestion.pipeline import IngestionPipeline
from docket.knowledge.sources.manager import SourceManager
from docket.intelligence.tables.candidates import (
    CandidateEngine, extract_constraints, generate, select,
)
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.plan import Aggregate, Count, Lookup, Pairwise

# ---------------------------------------------------------------------------------------------------------------
# helpers: hand-built records in the shape `TableEngine.records()` returns
# ---------------------------------------------------------------------------------------------------------------


def _cell(column_id: str, value) -> dict:
    if value is None:
        return {"column_id": column_id, "value": None, "value_type": "empty"}
    if isinstance(value, bool):
        return {"column_id": column_id, "value": value, "value_type": "boolean"}
    if isinstance(value, (int, float, Decimal)):
        return {"column_id": column_id, "value": value, "value_type": "number",
                "derived": {"type": "number", "number": str(value)}}
    return {"column_id": column_id, "value": value, "value_type": "text"}


def record(columns, rows, *, name="table.csv", version="v1", kind="csv", sheet="S") -> dict:
    """``columns``: names, or ``(name, header_path)``. ``rows``: value lists, or ``(values, parent path)`` pairs, or
    ``("section", label)`` marker rows."""
    cols = []
    for index, column in enumerate(columns):
        label, path = column if isinstance(column, tuple) else (column, [column])
        cols.append({"id": f"sc_{version}_{index}", "name": label, "header_path": list(path), "index": index})
    out = []
    for number, row in enumerate(rows):
        if row[0] == "section":
            out.append({"id": f"sr_{version}_{number}", "index": number, "role": "section", "passages": [], "coverage": 1.0,
                        "locator": {"sheet": sheet, "row": number + 2}, "cells": [_cell(cols[0]["id"], row[1])]})
            continue
        values, parents = row if isinstance(row, tuple) else (row, None)
        item = {"id": f"sr_{version}_{number}", "index": number, "passages": [f"c{number}"], "coverage": 1.0,
                "locator": {"sheet": sheet, "row": number + 2},
                "cells": [_cell(c["id"], v) for c, v in zip(cols, values, strict=True)]}
        if parents:
            item["context"] = {"basis": "section_label_row", "path": list(parents)}
        out.append(item)
    return {"identity": {"file_name": name, "evidence_version_id": version, "content_hash": "h"}, "kind": kind,
            "tables": [{"id": f"st_{version}", "sheet": sheet, "columns": cols, "rows": out, "preamble": [],
                        "header_basis": "first_record"}]}


def run(question, *records, allowed=None, **kwargs):
    by_id = {r["identity"]["evidence_version_id"]: r for r in records}
    gen = generate(question, by_id, list(by_id) if allowed is None else allowed, **kwargs)
    return gen, select(gen)


PENGUINS = record(
    ["Name", "Species", "Island", "Mass g", "Alive"],
    [
        ["Ann", "Adelie", "Dream", 3500, 1], ["Bob", "Adelie", "Dream", 4200, 0], ["Cy", "Adelie", "Biscoe", 4600, 1],
        ["Di", "Gentoo", "Biscoe", 5200, 1], ["Ed", "Gentoo", "Dream", 5600, 1], ["Flo", "Gentoo", "Biscoe", 4900, 0],
    ],
    name="penguins.csv", version="vp",
)


def power(*, gas=None, order=None, extra=None, rename=None):
    """EIA-like: a year section above its months. Natural gas / coal for 2024 and 2025."""
    gas = gas or {("2024", "January"): 100, ("2024", "February"): 90, ("2024", "March"): 95,
                  ("2025", "January"): 110, ("2025", "February"): 120, ("2025", "March"): 130}
    gas_name = rename or "Net Generation Natural Gas"
    columns = ["Period", gas_name, "Net Generation Coal"] + ([extra[0]] if extra else [])
    rows = []
    for (year, month), value in gas.items():
        values = [month, value, value // 2] + ([extra[1](value)] if extra else [])
        rows.append((values, [f"Year {year}"]))
    if order:
        rows = rows[::-1]
        columns = [columns[0], *reversed(columns[1:])]
        rows = [(([v[0], *reversed(v[1:])]), p) for v, p in rows]
    return record(columns, rows, name="power.xlsx", version="vw", kind="workbook")


POWER_Q = "What was the net generation of natural gas in January 2025?"


# ---------------------------------------------------------------------------------------------------------------
# constraints
# ---------------------------------------------------------------------------------------------------------------


def test_constraints_cues_entities_periods_thresholds():
    c = extract_constraints(
        "How many Adelie penguins on Dream island weigh more than 5.5 thousand grams, not counting EIA data in Q3 2024 or May 2025?")
    assert "count" in c.operation_cues and c.negated
    assert set(c.entities) >= {"Adelie", "Dream", "EIA"} and "May" not in c.entities and "How" not in c.entities
    assert [(p.kind, p.year, p.month, p.quarter) for p in c.periods] == [
        ("quarter_year", "2024", None, "q3"), ("month_year", "2025", "may", None)]
    (t,) = c.thresholds
    assert (t.op, t.number, t.unit) == ("gt", Decimal(5500), "grams")
    assert Decimal("5.5") in c.numbers and "island" in c.tokens and "more" not in c.tokens  # threshold phrase removed


def test_constraints_scales_and_quotes():
    c = extract_constraints('Which "Bay Area" office had revenue over 10 million, and after 2010?')
    assert c.entities == ("Bay Area",)
    assert [(t.op, t.number) for t in c.thresholds] == [("gt", Decimal(10_000_000)), ("gt", Decimal(2010))]
    assert c.periods == ()  # the year is part of a threshold


def test_operation_cue_words():
    cue = lambda q: set(extract_constraints(q).operation_cues)  # noqa: E731
    assert {"sum"} <= cue("What is the total sales?") and {"average"} <= cue("the mean age")
    assert {"min"} <= cue("the lowest price") and {"max"} <= cue("the largest city")
    assert {"difference"} <= cue("How much more was March than January?") and cue("What is the name of Ann?") == set()


# ---------------------------------------------------------------------------------------------------------------
# part A: generation and selection on synthetic records
# ---------------------------------------------------------------------------------------------------------------


def test_lookup_binds_a_name_and_one_target_column():
    gen, sel = run("What is the Mass g of Cy?", PENGUINS)
    assert sel.status == "selected"
    plan = sel.candidate.plan
    assert isinstance(plan, Lookup) and plan.columns == ["Mass g"]
    assert [(f.column, f.op, f.value) for f in plan.filters] == [("Name", "eq", "Cy")]
    assert gen.tables_linked == 1 and gen.unbound_entities == []


def test_count_with_two_categories_and_a_numeric_threshold():
    # Adelie on Dream weighing over 3600: Bob (4200) only -- Ann is 3500; the engine would answer 1.
    gen, sel = run("How many Adelie penguins on Dream island weigh more than 3600 grams?", PENGUINS)
    assert sel.status == "selected", (sel.reason, [c.signature for c in gen.candidates[:3]])
    plan = sel.candidate.plan
    assert isinstance(plan, Count)
    assert {(f.column, f.op, f.value) for f in plan.filters} == {
        ("Species", "eq", "Adelie"), ("Island", "eq", "Dream"), ("Mass g", "gt", "3600")}
    assert sel.candidate.features["range"] > 0  # 3600 lies inside the observed 3500..5600


def test_threshold_outside_a_columns_range_is_penalised():
    gen, _ = run("How many penguins weigh more than 3600?", PENGUINS)
    # the only numeric column for which 3600 is compatible is Mass g; Alive (0/1) is a boolean, never a threshold column
    top = gen.candidates[0]
    assert top.features["range"] > 0 and top.plan.filters[0].column == "Mass g"


def test_boolean_column_binds_by_its_name_and_negation_flips_it():
    _, yes = run("How many penguins are alive?", PENGUINS)
    _, no = run("How many penguins are not alive?", PENGUINS)
    assert yes.status == no.status == "selected"
    assert [(f.column, f.value) for f in yes.candidate.plan.filters] == [("Alive", "1")]
    assert [(f.column, f.value) for f in no.candidate.plan.filters] == [("Alive", "0")]


def test_sum_over_three_named_months_uses_the_parent_form():
    # 2025 January + February + March = 110 + 120 + 130 = 360
    gen, sel = run("What is the total net generation of natural gas in January, February and March 2025?", power())
    assert sel.status == "selected", (sel.reason, [c.signature for c in gen.candidates[:3]])
    plan = sel.candidate.plan
    assert isinstance(plan, Aggregate) and plan.operation == "sum" and plan.column == "Net Generation Natural Gas"
    (flt,) = plan.filters
    assert flt.op == "in" and flt.values == ["Year 2025 / January", "Year 2025 / February", "Year 2025 / March"]


def test_difference_left_minus_right_follows_the_question():
    gen, sel = run("What is the difference in natural gas generation between March 2025 and January 2025?", power())
    assert sel.status == "selected"
    plan = sel.candidate.plan
    assert isinstance(plan, Pairwise) and plan.operation == "difference"
    assert plan.left.filters[0].value == "Year 2025 / March" and plan.right.filters[0].value == "Year 2025 / January"
    # "grew from X to Y": the later-mentioned side is the left operand (Y - X)
    _, grew = run("How much did natural gas generation grow from January 2025 to March 2025?", power())
    assert grew.status == "selected"
    assert grew.candidate.plan.left.filters[0].value == "Year 2025 / March"
    assert grew.candidate.plan.right.filters[0].value == "Year 2025 / January"


def test_accounting_prefix_and_leading_dot_labels_are_written_as_stored():
    bea = record(
        ["Line", ("2024 / Jan.", ["Seasonally adjusted", "2024", "Jan."]), ("2024 / Feb.", ["Seasonally adjusted", "2024", "Feb."])],
        [["Equals: Personal saving", 10, 12], ["Less: Personal outlays", 20, 22]], name="bea.pdf", version="vb", kind="workbook")
    _, sel = run("What was personal saving in Feb. 2024?", bea)
    assert sel.status == "selected"
    plan = sel.candidate.plan
    assert plan.filters[0].value == "Equals: Personal saving" and plan.columns == ["2024 / Feb."]
    census = record(["Geographic Area", "Population"], [[".California", 39], [".Florida", 22]], name="census.xlsx", version="vc", kind="workbook")
    _, sel = run("What was the population of Florida?", census)
    assert sel.status == "selected" and sel.candidate.plan.filters[0].value == ".Florida"


def test_operation_cue_agreement_picks_the_operation():
    _, many = run("How many penguins are on Dream island?", PENGUINS)
    _, mean = run("What is the average Mass g of penguins on Dream island?", PENGUINS)
    _, top = run("What is the highest Mass g of Gentoo penguins?", PENGUINS)
    assert isinstance(many.candidate.plan, Count)
    assert mean.candidate.plan.operation == "average" and top.candidate.plan.operation == "max"
    assert mean.candidate.features["cue"] > 0 and many.candidate.features["cue"] > 0


def test_unauthorized_record_is_never_read():
    class Sealed(dict):
        def __getitem__(self, key):
            raise AssertionError("content of an unauthorized record was read")

        get = items = values = __getitem__

    sealed = Sealed()
    ok = record(["Name", "Mass g"], [["Ann", 1], ["Bob", 2]], name="ok.csv", version="v_ok")
    gen = generate("What is the Mass g of Zed?", {"v_ok": ok, "v_secret": sealed}, ["v_ok"])
    assert gen.rejected["unauthorized"] == 1 and gen.candidates == []
    assert all(c.version_id == "v_ok" for c in gen.candidates)
    gen = generate("What is the Mass g of Bob?", {"v_ok": ok, "v_secret": sealed}, ["v_ok"])
    assert gen.candidates and gen.rejected["unauthorized"] == 1


def test_candidate_cap_and_considered_counting():
    question = "What is the average Mass g of alive Adelie penguins on Dream island?"
    big = generate(question, {"vp": PENGUINS}, ["vp"], limit=1000)
    assert big.pruned == 0 and big.considered == len(big.candidates) > 3
    assert len({c.signature for c in big.candidates}) == len(big.candidates)
    scores = [c.score for c in big.candidates]
    assert scores == sorted(scores, reverse=True)
    small = generate(question, {"vp": PENGUINS}, ["vp"], limit=3)
    assert len(small.candidates) == 3 and small.considered == big.considered
    assert small.pruned == small.considered - 3 > 0
    assert [c.signature for c in small.candidates] == [c.signature for c in big.candidates[:3]]


def test_nothing_linked_is_not_applicable_and_selection_thresholds():
    gen, sel = run("What is the weather in Paris tomorrow?", PENGUINS)
    assert gen.tables_linked == 0 and sel.status == "not_applicable"
    _, strict = run("What is the Mass g of Cy?", PENGUINS)
    sel = select(generate("What is the Mass g of Cy?", {"vp": PENGUINS}, ["vp"]), min_score=999)
    assert strict.status == "selected" and sel.status == "unresolved"


# ---------------------------------------------------------------------------------------------------------------
# counterfactuals
# ---------------------------------------------------------------------------------------------------------------


def _pick(question, rec):
    gen, sel = run(question, rec)
    assert sel.status == "selected", (sel.reason, [(c.signature, c.score) for c in gen.candidates[:3]])
    return sel


def test_counterfactual_numeric_values_do_not_change_the_selection():
    base = _pick(POWER_Q, power())
    other = _pick(POWER_Q, power(gas={("2024", "January"): 7, ("2024", "February"): 1, ("2024", "March"): 99,
                                      ("2025", "January"): 3, ("2025", "February"): 8, ("2025", "March"): 4}))
    assert base.candidate.signature == other.candidate.signature
    assert base.candidate.plan.model_dump() == {**other.candidate.plan.model_dump(), "table": base.candidate.plan.table}


def test_counterfactual_reordering_rows_and_columns_keeps_the_program():
    assert _pick(POWER_Q, power()).candidate.signature == _pick(POWER_Q, power(order=True)).candidate.signature


def test_counterfactual_header_token_permutation_selects_the_same_column():
    sel = _pick(POWER_Q, power(rename="Natural Gas Net Generation"))
    assert sel.candidate.features["targets"] == ["Natural Gas Net Generation"]
    assert sel.candidate.plan.filters[0].value == "Year 2025 / January"


def test_counterfactual_distractor_measure_column_does_not_win():
    sel = _pick(POWER_Q, power(extra=("Net Generation Natural Gas Percent Change", lambda v: v // 10)))
    assert sel.candidate.features["targets"] == ["Net Generation Natural Gas"]
    assert sel.margin >= 0.75
    # but when the question asks for the change, the change column wins
    gen, sel = run("What was the net generation of natural gas percent change in January 2025?",
                   power(extra=("Net Generation Natural Gas Percent Change", lambda v: v // 10)))
    assert sel.status == "selected" and sel.candidate.features["targets"] == ["Net Generation Natural Gas Percent Change"]


def test_counterfactual_repeated_label_across_sections():
    both = record(
        ["Line", "Percent change"],
        [("section", "Personal income:"), (["Current dollars", 0.4], ["Personal income:"]),
         ("section", "Disposable personal income:"), (["Current dollars", 0.2], ["Disposable personal income:"])],
        name="bea.pdf", version="vs", kind="workbook")
    _, sel = run("What is the percent change of current dollars in disposable personal income?", both)
    assert sel.status == "selected"
    assert sel.candidate.plan.filters[0].value == "Disposable personal income: / Current dollars"
    gen, vague = run("What is the percent change of current dollars?", both)
    assert vague.status == "ambiguous" and vague.margin < 0.75, [(c.signature, c.score) for c in gen.candidates[:3]]


def test_counterfactual_missing_year_is_ambiguous_and_unknown_year_is_unresolved():
    _, sel = run("What was the net generation of natural gas in February?", power())
    assert sel.status == "ambiguous"  # February exists under 2024 and 2025: one candidate per reading, no guess
    gen, sel = run("What was the net generation of natural gas in January 2031?", power())
    assert sel.status == "unresolved" and gen.unbound_periods == ["January 2031"] and gen.candidates == []


def test_counterfactual_removed_entity_is_unresolved_never_another_row():
    with_zed = record(["Name", "Mass g"], [["Ann", 1], ["Zorblax", 9]], name="t.csv", version="v1")
    without = record(["Name", "Mass g"], [["Ann", 1], ["Bob", 2]], name="t.csv", version="v1")
    question = "What is the Mass g of Zorblax?"
    assert run(question, with_zed)[1].status == "selected"
    gen, sel = run(question, without)
    assert sel.status == "unresolved" and gen.unbound_entities == ["Zorblax"]
    assert gen.candidates == [] and gen.rejected["entity_unbound"] > 0


def test_counterfactual_duplicate_column_names_are_rejected():
    dup = record(["Name", "Amount", "Amount"], [["Ann", 1, 2], ["Bob", 3, 4]], name="dup.csv", version="vd")
    gen, sel = run("What is the Amount of Ann?", dup)
    assert gen.rejected["ambiguous_column_name"] > 0
    assert all("Amount" not in c.features["targets"] for c in gen.candidates) and sel.status != "selected"


# ---------------------------------------------------------------------------------------------------------------
# part B: a small CSV through the real ingestion, structured store and engine
# ---------------------------------------------------------------------------------------------------------------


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


ORDERS = [
    ["Order", "Region", "Status", "Units", "Amount (GBP)"],
    ["O-1001", "North", "open", "5", "1,250.50"],
    ["O-1002", "North", "closed", "3", "300.25"],
    ["O-1003", "South", "closed", "0", "99.99"],
    ["O-1004", "South", "open", "7", "45.00"],
    ["O-1005", "East", "open", "2", "1000.00"],
]


@pytest.fixture()
def orders(lib):
    _csv(lib, "orders.csv", ORDERS)
    _csv(lib, "other.csv", [["Item", "Cost"], ["Pen", "2"], ["Ink", "5"]])
    return lib, lib.ingest()


def test_db_count_answer_is_computed_and_cited(orders):
    lib, ids = orders
    outcome = CandidateEngine(lib.engine).run("How many open orders are in the North region?", [ids["orders.csv"]])
    # open and North: O-1001 only
    assert outcome.status == "answered", outcome.record["candidate_engine"]
    assert outcome.answer.startswith("Count of rows where") and "Region is North" in outcome.answer
    assert "Status is open" in outcome.answer and ": 1 [orders.csv" in outcome.answer
    info = outcome.record["candidate_engine"]
    assert info["model_calls"] == 0 and info["status"] == "selected" and info["considered"] >= 1
    assert outcome.record["result"] == "1" and outcome.document == "orders.csv"
    assert outcome.evidence and all(e.citation_label in outcome.answer for e in outcome.evidence)


def test_db_sum_and_lookup_values(orders):
    lib, ids = orders
    engine = CandidateEngine(lib.engine)
    total = engine.run("What is the total amount in GBP for orders in the North region?", [ids["orders.csv"]])
    # 1,250.50 + 300.25
    assert total.status == "answered" and "1,550.75 GBP" in total.answer and total.evidence
    single = engine.run("What is the amount for order O-1003?", [ids["orders.csv"]])
    assert single.status == "answered" and "99.99" in single.answer  # one row, one value
    assert single.record["candidate_engine"]["selected"].startswith("lookup#")


def test_db_out_of_scope_versions_give_no_content(orders):
    lib, ids = orders
    engine = CandidateEngine(lib.engine)
    nothing = engine.run("What is the total amount in GBP for orders in the North region?", [])
    assert nothing.status == "not_applicable" and nothing.answer is None
    elsewhere = engine.run("What is the total amount in GBP for orders in the North region?", [ids["other.csv"]])
    assert elsewhere.status in ("not_applicable", "limitation") and elsewhere.evidence == []
    assert "1,550.75" not in (elsewhere.answer or "") and "orders.csv" not in (elsewhere.answer or "")


def test_db_unbound_entity_is_a_limitation_not_another_row(orders):
    lib, ids = orders
    outcome = CandidateEngine(lib.engine).run("What is the amount for order O-9999?", [ids["orders.csv"]])
    assert outcome.status == "limitation" and outcome.evidence == []
    assert "99.99" not in plain(outcome.answer) and "No figure is given" in outcome.answer


# ---------------------------------------------------------------------------------------------------------------
# A0 golden regression: the DIR-01 behaviour, captured before the ablation switches existed
# ---------------------------------------------------------------------------------------------------------------

_BEA_SMALL = record(
    ["Line", ("2024 / Jan.", ["Seasonally adjusted", "2024", "Jan."]), ("2024 / Feb.", ["Seasonally adjusted", "2024", "Feb."])],
    [["Equals: Personal saving", 10, 12], ["Less: Personal outlays", 20, 22]], name="bea.pdf", version="vb", kind="workbook")

_A0_GOLDEN = [
    ("What is the Mass g of Cy?", PENGUINS, "selected", [("lookup#0#Name|eq|cy#Mass g", 9.65)]),
    ("How many Adelie penguins on Dream island weigh more than 3600 grams?", PENGUINS, "selected",
     [("count#0#Island|eq|dream;Mass g|gt|3600;Species|eq|adelie#", 9.154518)]),
    ("What is the average Mass g of penguins on Dream island?", PENGUINS, "selected",
     [("average#0#Island|eq|dream#Mass g", 9.46364)]),
    ("What is the total net generation of natural gas in January, February and March 2025?", power(), "selected",
     [("sum#0#Period|in|year 2025 m:feb+year 2025 m:jan+year 2025 m:mar#Net Generation Natural Gas", 12.3)]),
    ("What is the difference in natural gas generation between March 2025 and January 2025?", power(), "selected",
     [("difference#0#Period|eq|year 2025 m:mar&&Period|eq|year 2025 m:jan#Net Generation Natural Gas,Net Generation Natural Gas", 10.75),
      ("compare#0#Period|eq|year 2025 m:mar&&Period|eq|year 2025 m:jan#Net Generation Natural Gas,Net Generation Natural Gas", 5.162716)]),
    ("What was personal saving in Feb. 2024?", _BEA_SMALL, "selected", [("lookup#0#Line|eq|personal saving#2024 / Feb.", 9.05)]),
    ("How many more Adelie than Gentoo penguins are there?", PENGUINS, "unresolved", []),
    ("What was the percent change of natural gas in January 2025?", power(), "unresolved",
     [("lookup#0#Period|eq|year 2025 m:jan#Net Generation Natural Gas", 2.523818)]),
]


@pytest.mark.parametrize("question,rec,status,expected", _A0_GOLDEN)
def test_a0_reproduces_the_dir01_signatures_and_scores(question, rec, status, expected):
    from docket.intelligence.tables.candidates import A0
    for kwargs in ({}, {"variant": A0}, {"variant": A0, "captions": lambda v, t: ("Table 9 recovered caption",)}):
        gen, sel = run(question, rec, **kwargs)
        assert sel.status == status and gen.variant == "A0"
        assert [(c.signature, c.score) for c in gen.candidates[:len(expected)]] == expected
        assert not any("year_provenance" in c.features or "qualifiers" in c.features for c in gen.candidates)


# ---------------------------------------------------------------------------------------------------------------
# A1 / A2 golden regressions: the ablation presets must not move when new, default-off switches are added
# ---------------------------------------------------------------------------------------------------------------

_A1_GOLDEN = [
    ("What is the Mass g of Cy?", PENGUINS, "selected", [("lookup#0#Name|eq|cy#Mass g", 9.65), ("average#0#Name|eq|cy#Mass g", 7.9)]),
    ("How many Adelie penguins on Dream island weigh more than 3600 grams?", PENGUINS, "selected",
     [("count#0#Island|eq|dream;Mass g|gt|3600;Species|eq|adelie#", 9.154518),
      ("count#0#Island|eq|dream;Species|eq|adelie#", 6.354518)]),
    ("What is the average Mass g of penguins on Dream island?", PENGUINS, "selected",
     [("average#0#Island|eq|dream#Mass g", 9.46364), ("max#0#Island|eq|dream#Mass g", 4.454518)]),
]

_A2_GOLDEN = [
    ("What is the Mass g of Cy?", PENGUINS, "selected",
     [("lookup#0#Name|eq|cy#Mass g", 9.65), ("average#0#Name|eq|cy#Mass g", 7.9), ("max#0#Name|eq|cy#Mass g", 7.9)]),
    ("How many Adelie penguins on Dream island weigh more than 3600 grams?", PENGUINS, "selected",
     [("count#0#Island|eq|dream;Mass g|gt|3600;Species|eq|adelie#", 9.154518),
      ("count#0#Island|eq|dream;Species|eq|adelie#", 6.354518)]),
    ("What is the average Mass g of penguins on Dream island?", PENGUINS, "selected",
     [("average#0#Island|eq|dream#Mass g", 9.46364), ("max#0#Island|eq|dream#Mass g", 4.454518),
      ("min#0#Island|eq|dream#Mass g", 4.454518)]),
    ("What is the total net generation of natural gas in January, February and March 2025?", power(), "selected",
     [("sum#0#Period|in|year 2025 m:feb+year 2025 m:jan+year 2025 m:mar#Net Generation Natural Gas", 12.3),
      ("sum#0#Period|in|year 2025 m:feb+year 2025 m:jan+year 2025 m:mar#Net Generation Coal", 7.554561)]),
    ("What is the difference in natural gas generation between March 2025 and January 2025?", power(), "selected",
     [("difference#0#Period|eq|year 2025 m:mar&&Period|eq|year 2025 m:jan#Net Generation Natural Gas,Net Generation Natural Gas", 10.75),
      ("compare#0#Period|eq|year 2025 m:mar&&Period|eq|year 2025 m:jan#Net Generation Natural Gas,Net Generation Natural Gas", 5.162716)]),
    ("What was personal saving in Feb. 2024?", _BEA_SMALL, "selected", [("lookup#0#Line|eq|personal saving#2024 / Feb.", 9.05)]),
    ("What was the percent change of natural gas in January 2025?", power(), "unresolved", [("count#0#Period|eq|year 2025 m:jan#", -2.0)]),
    ("What was the net generation of natural gas in January 2025?", power(), "selected",
     [("lookup#0#Period|eq|year 2025 m:jan#Net Generation Natural Gas", 9.75),
      ("average#0#Period|eq|year 2025 m:jan#Net Generation Natural Gas", 8.0)]),
]


@pytest.mark.parametrize("name,golden", [("A1", _A1_GOLDEN), ("A2", _A2_GOLDEN)])
def test_a1_and_a2_signatures_and_scores_are_frozen(name, golden):
    from docket.intelligence.tables import candidates as C
    variant = getattr(C, name)
    for question, rec, status, expected in golden:
        gen, sel = run(question, rec, variant=variant)
        assert gen.variant == name and sel.status == status, question
        assert [(c.signature, c.score) for c in gen.candidates[:len(expected)]] == expected, question
        assert not any(k in c.features for c in gen.candidates for k in ("doc_affinity", "unexplained_share"))


def test_new_switches_are_off_in_every_older_preset():
    from docket.intelligence.tables.candidates import A0, A1, A2, A2P, A3
    for preset in (A0, A1, A2):
        assert not (preset.doc_affinity or preset.instruction_words or preset.row_scan or preset.semantic)
    assert (A2P.name, A3.name) == ("A2P", "A3") and A3.semantic and not A2P.semantic and A2P.row_scan


# ---------------------------------------------------------------------------------------------------------------
# document affinity
# ---------------------------------------------------------------------------------------------------------------


def test_document_period_is_kept_apart_from_data_periods():
    c = extract_constraints("According to the June 2024 release, what was the Mass g of Cy in 2023?")
    assert [p.raw for p in c.document_periods] == ["June 2024"] and [p.raw for p in c.periods] == ["2023"]
    assert extract_constraints("What is the Mass g of Cy?").document_periods == ()


@pytest.mark.parametrize("name,expected", [
    ("report_2024_06.csv", [("2024", "jun")]), ("report-2024-06-15.pdf", [("2024", "jun")]), ("rpt202406.xlsx", [("2024", "jun")]),
    ("Report_JUNE_2024.csv", [("2024", "jun")]), ("2024_march_report.csv", [("2024", "mar")]), ("annual_2023.csv", [("2023", None)]),
    ("report_final.csv", []), ("data_20240615.csv", []),
])
def test_file_name_dates(name, expected):
    from docket.intelligence.tables.candidates import file_dates
    assert file_dates(name) == expected


def _doc(name, version, value):
    return record(["Name", "Mass g"], [["Cy", value], ["Di", value + 1]], name=name, version=version)


def test_doc_affinity_picks_the_document_the_question_names_and_is_neutral_without_dates():
    from docket.intelligence.tables.candidates import A2, A2P
    question = "According to the June 2024 release, what is the Mass g of Cy?"
    june, may = _doc("report_2024_06.csv", "v6", 1), _doc("report_2024_05.csv", "v5", 2)
    gen0, before = run(question, june, may, variant=A2)
    assert before.status != "selected" and gen0.candidates[0].score == gen0.candidates[1].score  # a tie without the file-name evidence
    gen, sel = run(question, june, may, variant=A2P)
    assert sel.status == "selected" and sel.candidate.version_id == "v6"
    assert sel.candidate.features["doc_affinity"] == 3.0
    assert sel.runner_up.features["doc_affinity"] == -3.0 and sel.margin >= 6.0
    for names in (("report_a.csv", "report_b.csv"), ("report_2024.csv", "report_final.csv")):  # no comparable date: neutral
        a, b = _doc(names[0], "va", 1), _doc(names[1], "vb", 2)
        gen1, neutral = run(question, a, b, variant=A2P)
        assert neutral.status != "selected", names  # still a tie: the file names say nothing, so nothing is picked
        assert gen1.candidates[0].score == gen1.candidates[1].score and gen1.candidates[0].features["doc_affinity"] == 0.0
    # the only authorized document states another month: penalised, but with no rival it is still not "rescued" or hidden
    gen, only = run(question, may, variant=A2P)
    assert gen.candidates[0].features["doc_affinity"] == -3.0


# ---------------------------------------------------------------------------------------------------------------
# instruction words and unexplained content words
# ---------------------------------------------------------------------------------------------------------------


def test_instruction_words_are_not_content_and_do_not_lower_the_score():
    from docket.intelligence.tables.candidates import A2, A2P
    plain = "What is the Mass g of Cy?"
    styled = "Please tell me, to two decimals and rounded to the nearest, approximately what is the Mass g of Cy exactly?"
    t = extract_constraints(styled, fixes=True, instruction_words=True).tokens
    assert not set(t) & {"round", "rounded", "decimal", "nearest", "approximately", "please", "exactly", "two"}
    assert "two" in extract_constraints("Which two penguins", fixes=True, instruction_words=True).tokens  # a number word elsewhere stays
    assert "thousand" in extract_constraints("sales in thousand dollars", fixes=True, instruction_words=True).tokens
    base = run(plain, PENGUINS, variant=A2P)[0].candidates[0]
    styled_best = run(styled, PENGUINS, variant=A2P)[0].candidates[0]
    assert styled_best.signature == base.signature and styled_best.score >= base.score - 1e-9
    assert run(styled, PENGUINS, variant=A2)[0].candidates[0].score < base.score  # the old behaviour lowered it


def test_a_program_that_explains_a_content_word_beats_one_that_never_mentions_it():
    from docket.intelligence.tables.candidates import A2P
    both = record(["Name", "Mass g", "Gross Mass g"], [["Cy", 4, 40], ["Di", 5, 50]], name="t.csv", version="vt")
    gen, sel = run("What is the gross Mass g of Cy?", both, variant=A2P)
    assert sel.status == "selected" and sel.candidate.features["targets"] == ["Gross Mass g"]
    ranked = {tuple(c.features["targets"]): c for c in gen.candidates if c.features["operation"] == "lookup"}
    other = ranked[("Mass g",)]
    assert "gross" in other.features["unexplained"] and other.features["unexplained_share"] > 0
    assert ranked[("Gross Mass g",)].features["unexplained_share"] == 0.0


# ---------------------------------------------------------------------------------------------------------------
# row scan: count of one row's cells across a period range
# ---------------------------------------------------------------------------------------------------------------

_MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug"]


def monthly(values, *, drop=None, blank=None, bad=None, name="monthly.csv", version="vm"):
    cols = ["Item", *((f"{m} 2024", ["Sales", f"{m} 2024"]) for m in _MONTHS if m != drop)]
    rows = []
    for item, base in (("Widget revenue", values), ("Gadget revenue", [v + 5 for v in values])):
        row = [item]
        for m, v in zip(_MONTHS, base, strict=True):
            if m == drop:
                continue
            row.append(None if (blank == m and item == "Widget revenue") else "n/a" if (bad == m and item == "Widget revenue") else v)
        rows.append(row)
    return record(cols, rows, name=name, version=version)


_VALUES = [10, 20, 30, 40, 50, 60, 70, 80]
_SCAN_Q = "In how many of the months from January 2024 through June 2024 was Widget revenue at least 25?"


def _scan_candidate(rec, question=_SCAN_Q):
    from docket.intelligence.tables.candidates import A2P
    gen, sel = run(question, rec, variant=A2P)
    return gen, sel


def test_row_scan_is_built_over_the_contiguous_range_and_beats_other_programs():
    from docket.intelligence.tables.rowscan import RowScan
    gen, sel = _scan_candidate(monthly(_VALUES))
    assert sel.status == "selected" and isinstance(sel.candidate.plan, RowScan), (sel.reason, [c.signature for c in gen.candidates[:3]])
    plan = sel.candidate.plan
    assert plan.columns == tuple(f"{m} 2024" for m in _MONTHS[:6]) and (plan.op, plan.number) == ("gte", Decimal(25))
    assert [(f.column, f.value) for f in plan.filters] == [("Item", "Widget revenue")]
    assert sel.candidate.signature.startswith("row_scan#0#Item|eq|widget revenue#Jan 2024,")
    assert sel.candidate.features["operation"] == "row_scan" and sel.candidate.features["cue"] > 0
    assert sel.candidate.features["thresholds_missed"] == 0 and sel.candidate.features["periods_bound"] == 2
    # the same question without the switch builds no scan
    from docket.intelligence.tables.candidates import A2
    assert not any(c.signature.startswith("row_scan") for c in run(_SCAN_Q, monthly(_VALUES), variant=A2)[0].candidates)
    # endpoints can be written "between X and Y", and the year may be stated once
    _, sel2 = _scan_candidate(monthly(_VALUES), "In how many months between March 2024 and August 2024 was Gadget revenue below 60?")
    assert sel2.status == "selected" and sel2.candidate.plan.columns[0] == "Mar 2024" and sel2.candidate.plan.columns[-1] == "Aug 2024"
    _, sel3 = _scan_candidate(monthly(_VALUES), "In how many of the months from March through August 2024 was Gadget revenue below 60?")
    assert sel3.status == "selected" and sel3.candidate.plan.columns == sel2.candidate.plan.columns


def test_row_scan_range_must_be_complete():
    gen, sel = _scan_candidate(monthly(_VALUES, drop="Apr"))
    assert not any(c.signature.startswith("row_scan") for c in gen.candidates)
    assert gen.rejected.get("range_incomplete", 0) > 0 and sel.status != "selected"


def test_row_scan_counting_is_decimal_exact_and_a_bad_cell_is_a_refusal_not_a_skip():
    from docket.intelligence.tables.errors import Refusal
    from docket.intelligence.tables.rowscan import RowScan, count_cells
    plan = RowScan("t", (), ("a", "b", "c", "d"), "gte", Decimal("25.10"))
    op = lambda col, text: SimpleNamespace(column=col, original=text, chunk_ids=(f"c-{col}",))  # noqa: E731
    out = count_cells([op("a", "25.10"), op("b", "25.0999"), op("c", "1,030.5"), op("d", "(3.0)")], plan)
    assert out.count == 2 and [c["meets"] for c in out.cells] == [True, False, True, False]
    for operands, code in (([op("a", "1"), op("b", None), op("c", "9"), op("d", "9")], "missing_values"),
                           ([op("a", "1"), op("b", "  "), op("c", "9"), op("d", "9")], "missing_values"),
                           ([op("a", "1"), op("b", "n/a"), op("c", "9"), op("d", "9")], "malformed_values"),
                           ([op("a", "1"), op("b", "2"), op("c", "9")], "missing_values")):
        with pytest.raises(Refusal) as caught:
            count_cells(operands, plan)
        assert caught.value.code == code


def test_row_scan_predicts_a_refusal_for_a_blank_cell():
    gen, sel = _scan_candidate(monthly(_VALUES, blank="Mar"))
    scan = next(c for c in gen.candidates if c.signature.startswith("row_scan"))
    assert scan.features["predicted_refusal"] == "missing_values"


@pytest.fixture()
def monthly_csv(lib):
    def write(name, values, blank=None):
        header = ["Item", *(f"{m} 2024" for m in _MONTHS)]
        rows = [["Widget revenue", *("" if m == blank else str(v) for m, v in zip(_MONTHS, values, strict=True))],
                ["Gadget revenue", *(str(v + 5) for v in values)]]
        _csv(lib, name, [header, *rows])
    return lib, write


def test_db_row_scan_counts_and_cites_every_month(monthly_csv):
    from docket.intelligence.tables.candidates import A2P
    lib, write = monthly_csv
    write("sales.csv", _VALUES)
    ids = lib.ingest()
    outcome = CandidateEngine(lib.engine, variant=A2P).run(_SCAN_Q, [ids["sales.csv"]])
    info = outcome.record["candidate_engine"]
    assert outcome.status == "answered", (info, outcome.answer)
    # Jan..Jun = 10 20 30 40 50 60; at least 25 -> 30, 40, 50, 60
    assert outcome.record["result"] == "4" and outcome.record["operation"] == "row_scan"
    assert "Count of columns at least 25: 4 of 6" in outcome.answer
    lines = [ln for ln in outcome.answer.splitlines() if ln.startswith("- ")]
    assert len(lines) == 6 and all("[" in ln and "sales.csv" in ln for ln in lines)  # every month carries a citation
    assert [ln.split(":")[0][2:] for ln in lines] == [f"{m} 2024" for m in _MONTHS[:6]]
    assert "(meets)" in lines[2] and "(does not meet)" in lines[1]
    cells = outcome.record["row_scan"]["cells"]
    assert len(cells) == 6 and all(cell["chunk_ids"] for cell in cells)  # provenance: operand chunk ids
    assert outcome.evidence and info["model_calls"] == 0 and info["embed_calls"] == 0 and info["variant"] == "A2P"
    assert all(e.citation_label in outcome.answer for e in outcome.evidence if e.chunk_id in {i for c in cells for i in c["chunk_ids"]})


def test_db_row_scan_with_a_blank_month_refuses_instead_of_skipping(monthly_csv):
    from docket.intelligence.tables.candidates import A2P
    lib, write = monthly_csv
    write("gap.csv", _VALUES, blank="Mar")
    ids = lib.ingest()
    outcome = CandidateEngine(lib.engine, variant=A2P).run(_SCAN_Q, [ids["gap.csv"]])
    assert outcome.status == "limitation" and outcome.evidence == []
    assert outcome.record["refusal"]["code"] == "missing_values" and "Count of columns" not in outcome.answer
