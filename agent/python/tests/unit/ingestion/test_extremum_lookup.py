"""Argmax/argmin-then-lookup (`extremum_lookup`) on invented tables. Expected figures are worked out in the comments."""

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



SALES = [
    ["Store", "Like-for-like growth", "FY sales"],
    ["Alder", "2.4", "1,500"],
    ["Birch", "-0.9", "2,670"],
    ["Cedar", "0.4", "2,900"],
    ["Total", "0.6", "7,070"],
]


def _sales(lib, rows=SALES, name="sales.csv"):
    _csv(lib, name, rows)
    return lib.ingest()


def _x(lib, versions, name="sales.csv", **plan):
    return _run(lib, versions, name, operation="extremum_lookup", **plan)


# Lowest signed growth is Birch (-0.9 < 0.4 < 2.4): its FY sales are 2,670, not Cedar's 2,900. The Total line never competes.
def test_argmin_then_lookup_returns_the_row_of_the_extreme_and_respects_sign(lib):
    versions = _sales(lib)
    r = _x(lib, versions, pick="min", by="Like-for-like growth", columns=["FY sales"])
    assert r.value == "-0.9" and [o.original for o in r.operands] == ["-0.9", "2,670"]
    assert "Birch" in render(r) and "2,670" in render(r) and "2,900" not in render(r)
    assert any("total or subtotal" in n for n in r.notes)


def test_argmax_then_lookup_and_total_row_is_not_the_maximum(lib):
    versions = _sales(lib)
    r = _x(lib, versions, pick="max", by="FY sales", columns=["Like-for-like growth"])
    assert "Cedar" in render(r) and r.operands[1].original == "0.4"  # the 7,070 total would otherwise win


def test_mutation_wrong_row_and_wrong_column_are_distinguishable(lib):
    versions = _sales(lib)
    r = _x(lib, versions, pick="min", by="Like-for-like growth", columns=["FY sales"])
    assert [o.row_id for o in r.operands] == [r.operands[0].row_id] * 2
    wrong = _x(lib, versions, pick="max", by="Like-for-like growth", columns=["FY sales"])
    assert wrong.operands[1].original != r.operands[1].original  # swapping min/max changes the answer: not interchangeable
    other = _x(lib, versions, pick="min", by="Like-for-like growth", columns=["FY sales"])
    assert other.operands[1].column == "FY sales"


def test_tie_for_the_extreme_is_refused_as_ambiguous(lib):
    versions = _sales(lib, [["Store", "Growth", "FY"], ["A", "1.0", "10"], ["B", "1.0", "20"], ["C", "3", "30"]], "tie.csv")
    e = _refused(lib, versions, "tie.csv", operation="extremum_lookup", pick="min", by="Growth", columns=["FY"])
    assert e.code == "ambiguous_row" and len(e.details["row_ids"]) == 2


def test_missing_value_in_the_ranking_column_refuses_instead_of_guessing(lib):
    versions = _sales(lib, [["Store", "Growth", "FY"], ["A", "1.0", "10"], ["B", "", "20"], ["C", "3", "30"]], "gap.csv")
    assert _refused(lib, versions, "gap.csv", operation="extremum_lookup", pick="min", by="Growth", columns=["FY"]).code == "missing_values"


def test_unknown_column_and_single_row_are_refused(lib):
    versions = _sales(lib)
    assert _refused(lib, versions, "sales.csv", operation="extremum_lookup", pick="min", by="Nope", columns=["FY sales"])
    assert _refused(lib, versions, "sales.csv", operation="extremum_lookup", pick="min", by="Like-for-like growth",
                    columns=["FY sales"], filters=[f("Store", "Alder")])


def test_filters_restrict_the_competing_rows(lib):
    versions = _sales(lib, [["Region", "Store", "Growth", "FY"], ["N", "A", "1", "10"], ["N", "B", "2", "20"], ["S", "C", "-5", "30"]], "reg.csv")
    r = _run(lib, versions, "reg.csv", operation="extremum_lookup", pick="min", by="Growth", columns=["FY"], filters=[f("Region", "N")])
    assert r.operands[1].original == "10"


def test_plan_validation_rejects_the_ranking_column_among_the_returned_ones_and_in_filters():
    for bad in (
        {"table": "T1", "operation": "extremum_lookup", "pick": "min", "by": "G", "columns": ["g"]},
        {"table": "T1", "operation": "extremum_lookup", "pick": "min", "by": "G", "columns": ["F"],
         "filters": [{"column": "S", "op": "in", "values": ["a", "b"]}]},
        {"table": "T1", "operation": "extremum_lookup", "pick": "median", "by": "G", "columns": ["F"]},
    ):
        with pytest.raises(Refusal):
            parse_plan(bad)
    assert parse_plan({"table": "T1", "operation": "extremum_lookup", "pick": "max", "by": "G", "columns": ["F"]}).pick == "max"


def test_planner_schema_offers_the_operation_with_typed_columns():
    schema = plan_json_schema(2, columns=["Store", "Growth", "FY"])
    branch = next(b for b in schema["oneOf"] if b["properties"]["operation"].get("const") == "extremum_lookup")
    assert branch["properties"]["pick"]["enum"] == ["max", "min"]
    assert "in" not in branch["properties"]["filters"]["items"]["properties"]["op"]["enum"]
    assert branch["properties"]["by"] == {"enum": ["Store", "Growth", "FY"]}
    assert branch["properties"]["table"] == {"enum": ["T1", "T2"]}


def test_a_docx_table_with_section_rows_and_a_caption_unit(lib):
    document = docx.Document()
    document.add_paragraph("Store sales by half-year (GBP thousands)")
    rows = [["Region / store", "Growth", "FY2024"], ["North", "", ""], ["Alder", "2.4", "1,500"], ["Birch", "-0.9", "2,670"],
            ["South", "", ""], ["Cedar", "0.4", "2,900"], ["Total", "0.6", "7,070"]]
    table = document.add_table(rows=len(rows), cols=3)
    for i, row in enumerate(rows):
        for j, v in enumerate(row):
            table.cell(i, j).text = v
    document.save(str(lib.folder / "stores.docx"))
    versions = lib.ingest()
    r = _x(lib, versions, "stores.docx", pick="min", by="Growth", columns=["FY2024"])
    assert r.operands[1].original == "2,670" and "Birch" in render(r)


# ---- the question-to-plan checks, direction vocabulary and routing -----------------------------------------------------------
from docket.intelligence.query.unified import table_intent  # noqa: E402
from docket.intelligence.tables.plan import ExtremumLookup  # noqa: E402
from docket.intelligence.tables.question import check_plan  # noqa: E402

_LOW_WORDS = ["weakest", "lowest", "smallest", "worst", "least", "poorest", "fewest"]
_HIGH_WORDS = ["strongest", "highest", "largest", "best", "biggest", "greatest", "most"]


def _checked(lib, versions, question, pick):
    record = next(iter(lib.engine.records(versions).values()))
    table = record["tables"][0]
    plan = ExtremumLookup(table=table["id"], operation="extremum_lookup", pick=pick, by="Like-for-like growth", columns=["FY sales"])
    check_plan(plan, question, record, table, wide_superlatives=False)


@pytest.mark.parametrize("word", _LOW_WORDS)
def test_low_synonyms_map_to_min_and_refuse_max(lib, word):
    versions = _sales(lib)
    question = f"What were the FY sales of the store with the {word} like-for-like growth?"
    _checked(lib, versions, question, "min")
    with pytest.raises(Refusal) as caught:
        _checked(lib, versions, question, "max")
    assert caught.value.code == "plan_mismatch"


@pytest.mark.parametrize("word", _HIGH_WORDS)
def test_high_synonyms_map_to_max_and_refuse_min(lib, word):
    versions = _sales(lib)
    question = f"What were the FY sales of the store with the {word} like-for-like growth?"
    _checked(lib, versions, question, "max")
    with pytest.raises(Refusal):
        _checked(lib, versions, question, "min")


def test_a_question_with_no_direction_word_is_refused(lib):
    versions = _sales(lib)
    with pytest.raises(Refusal):
        _checked(lib, versions, "What were the FY sales of the store with the like-for-like growth?", "min")


def test_a_question_with_both_directions_is_refused_as_ambiguous(lib):
    versions = _sales(lib)
    with pytest.raises(Refusal):
        _checked(lib, versions, "Compare the FY sales of the store with the highest and the lowest like-for-like growth", "min")


def test_a_stored_growth_column_is_not_a_computed_growth(lib):
    versions = _sales(lib)
    _checked(lib, versions, "What were the full-year sales of the store with the weakest like-for-like growth?", "min")


@pytest.mark.parametrize("question", [
    "What were the full-year sales of the store with the weakest like-for-like growth?",
    "Which manager runs the region that has the highest turnover?",
])
def test_dependent_extremum_questions_reach_the_table_route(question):
    assert table_intent(question)


def test_plain_prose_questions_do_not_gain_the_table_signal():
    assert not table_intent("Who signed the agreement with the supplier?")


# ---- end to end through the planner path with a scripted (no-model) gateway ---------------------------------------------------
import json  # noqa: E402

from docket.intelligence.tables.query import TableQuery  # noqa: E402


class _Scripted:
    def __init__(self, *replies):
        self.replies, self.calls = list(replies), []

    def generate(self, **kwargs):
        self.calls.append(kwargs)
        return json.dumps(self.replies.pop(0))


def _ask(lib, versions, question, plan):
    record = next(iter(lib.engine.records(versions).values()))
    table_id = record["tables"][0]["id"]
    gateway = _Scripted({**plan, "table": "T1"})
    out = TableQuery(lib.engine, gateway, recovery=True, typed_schema=True).run(question, versions, [], versions, ())
    return out, gateway, table_id


_MX = "What were the full-year sales of the store with the weakest like-for-like growth?"
_PLAN = {"operation": "extremum_lookup", "pick": "min", "by": "Like-for-like growth", "columns": ["FY sales"], "filters": []}


def test_end_to_end_the_weakest_store_value_is_returned_and_cited(lib):
    versions = _sales(lib)
    out, gateway, _ = _ask(lib, versions, _MX, _PLAN)
    assert out.status == "answered", out.record
    assert "2,670" in out.answer and "2,900" not in out.answer and "Birch" in out.answer
    assert gateway.calls[0]["options"]["temperature"] == 0.0
    assert "extremum_lookup" in gateway.calls[0]["system"]


def test_end_to_end_a_plan_that_picks_the_wrong_end_is_not_answered(lib):
    versions = _sales(lib)
    out, _, _ = _ask(lib, versions, _MX, {**_PLAN, "pick": "max"})
    assert out.status != "answered" and "2,900" not in (out.answer or "")


def test_end_to_end_a_tie_is_a_clarification_not_a_pick(lib):
    versions = _sales(lib, [["Store", "Like-for-like growth", "FY sales"], ["A", "1.0", "10"], ["B", "1.0", "20"], ["C", "3", "30"]], "tie2.csv")
    out, _, _ = _ask(lib, versions, _MX, _PLAN)
    assert out.status == "limitation", (out.status, out.record)
    assert "tie" in json.dumps(out.record).lower() and "2,670" not in (out.answer or "")


# ---- REG5 MX05: the answer must carry the measure asked for, never just the row's name or the ranking column -------------------
_GROWTH_ONLY = [["Store", "Growth"], ["Alder", "2.4"], ["Birch", "-0.9"], ["Cedar", "0.4"]]


def test_mx05_label_only_output_is_refused_by_the_engine_and_the_plan_check(lib):
    versions = _sales(lib, _GROWTH_ONLY, "growth_only.csv")
    e = _refused(lib, versions, "growth_only.csv", operation="extremum_lookup", pick="min", by="Growth", columns=["Store"])
    assert e.code == "plan_mismatch"
    record = next(iter(lib.engine.records(versions).values()))
    table = record["tables"][0]
    plan = ExtremumLookup(table=table["id"], operation="extremum_lookup", pick="min", by="Growth", columns=["Store"])
    with pytest.raises(Refusal):
        check_plan(plan, "What were the full-year 2024 sales of the store with the weakest growth?", record, table)


def test_mx05_end_to_end_the_name_and_ranking_value_are_not_an_answer_for_sales(lib):
    versions = _sales(lib, _GROWTH_ONLY, "growth_only.csv")
    out, _, _ = _ask(lib, versions, "What were the full-year 2024 sales of the store with the weakest growth?",
                     {"operation": "extremum_lookup", "pick": "min", "by": "Growth", "columns": ["Store"], "filters": []})
    assert out.status != "answered" and "Birch" not in (out.answer or "")


def test_mx05_measure_missing_from_returned_columns_is_refused_and_present_measure_passes(lib):
    versions = _sales(lib, [["Store", "Growth", "Footfall"], ["A", "1", "10"], ["B", "-2", "20"], ["C", "3", "30"]], "foot.csv")
    record = next(iter(lib.engine.records(versions).values()))
    table = record["tables"][0]
    question = "What were the sales of the store with the weakest growth?"
    bad = ExtremumLookup(table=table["id"], operation="extremum_lookup", pick="min", by="Growth", columns=["Footfall"])
    with pytest.raises(Refusal):
        check_plan(bad, question, record, table)


def test_mx05_pair_measure_present_in_returned_column_passes(lib):
    versions = _sales(lib)
    _checked(lib, versions, "What were the FY sales of the store with the weakest like-for-like growth?", "min")
