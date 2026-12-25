"""Synthetic CSVs ingested through the real pipeline (fake embeddings, no model), then read by the table engine:
scales a column heading or unit line abbreviates, and Indian digit grouping. All names and figures are invented."""

from __future__ import annotations

import json
from decimal import Decimal

import pytest
from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.core.db.models import EvidenceVersion
from docket.documents.ingestion.pipeline import IngestionPipeline
from docket.documents.parsing.docling_wrapper import DoclingParser
from docket.documents.parsing.recipes import docling_recipe
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.intelligence.query import completeness, direction, multisource
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.query import TableQuery
from docket.intelligence.tables.units import _header_units, declaration_statements, parse_amount
from docket.knowledge.evidence.manager import EvidenceManager
from docket.knowledge.sources.manager import SourceManager
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.manager import IndexManager
from docket.knowledge.index.vector_index import LanceIndexWriter

FILES = {
    "segments.csv": "Segment,Revenue ($bn),Cost (USD mn),Fees ($M),Grants (USD millions)\nAlpha,12,900,40,30\nBeta,7,450,20,10\n",
    "branches.csv": "Branch,Sales (₹ Cr),Target (Rs. in lakh),Floor space (m)\nPune,4,350,12\nGoa,2,150,9\n",
    "items.csv": 'Item,Amount (₹),Note\nWidgets,"1,23,456",a\nGadgets,"12,34,567.50",b\n',
}
FILES["regions.csv"] = "Region,Sales,Cost\nNorth,10,1\nSouth,20,2\nEast,30,3\nOverall,60,6\n"


@pytest.fixture
def library(migrated_sqlite_engine, tmp_path):
    folder, root = tmp_path / "docs", tmp_path / "evidence_store"
    folder.mkdir()
    for name, text in FILES.items():
        (folder / name).write_text(text, encoding="utf-8")
    for name in ("objects", "manifests", "quarantine", "trash"):
        (root / name).mkdir(parents=True)
    sessions, store = get_session_factory(migrated_sqlite_engine), ContentAddressedStore(root)
    settings = Settings(structured_evidence=True)
    parser = DoclingParser(generate_page_images=False, capture_structure=True)
    pipeline = IngestionPipeline(
        session_factory=sessions, evidence_manager=EvidenceManager(store, sessions), parser=parser,
        index_manager=IndexManager(FtsIndexWriter(migrated_sqlite_engine), LanceIndexWriter(tmp_path / "lancedb"),
                                   FakeInferenceGateway()),
        chunk_recipe=docling_recipe(settings, parser.parser_name, parser.parser_version), settings=settings,
    )
    assert pipeline.run_ingestion_for_source(SourceManager(sessions).register_source(folder).id).files_failed == 0
    with sessions() as session:
        versions = {v.file_path.rsplit("/", 1)[-1]: v.id for v in session.execute(select(EvidenceVersion)).scalars()}
    return TableEngine(sessions, store), versions


def _run(library, name, **plan):
    engine, versions = library
    table = engine.records([versions[name]])[versions[name]]["tables"][0]
    return engine.execute({"table": table["id"], **plan}, [versions[name]])


def _side(label_column, label, column):
    return {"filters": [{"column": label_column, "op": "eq", "value": label}], "column": column}


@pytest.mark.parametrize("text,number", [
    ("1,23,456", "123456"), ("12,34,567.50", "1234567.50"), ("₹1,23,456", "123456"), ("(1,23,456)", "-123456"),
])
def test_indian_digit_grouping_is_one_number(text, number):
    assert parse_amount(text)[0] == Decimal(number)


@pytest.mark.parametrize("text", ["1,23", "1,2,345", "12,34", "1,234,56", "01,23,456", "1,23,45", "1,23,456,789", "1,234,567,89"])
def test_groupings_that_are_not_a_number_stay_text(text):
    assert parse_amount(text) is None


def test_indian_grouped_column_is_summed_exactly(library):
    total = _run(library, "items.csv", operation="sum", column="Amount (₹)")
    assert (Decimal(total.value), total.unit) == (Decimal("1358023.50"), "INR")


def test_abbreviated_scales_are_part_of_the_unit(library):
    def unit(name, column, label=("Segment", "Alpha")):
        plan = {"operation": "sum", "filters": [{"column": label[0], "op": "eq", "value": label[1]}], "column": column}
        return _run(library, name, **plan).unit

    assert unit("segments.csv", "Revenue ($bn)") == "USD billions"
    assert unit("segments.csv", "Cost (USD mn)") == "USD millions"
    assert unit("segments.csv", "Fees ($M)") == "USD M"  # "M" is not read as metres, nor expanded
    assert unit("branches.csv", "Sales (₹ Cr)", ("Branch", "Pune")) == "INR crores"
    assert unit("branches.csv", "Target (Rs. in lakh)", ("Branch", "Pune")) == "INR lakhs"
    assert unit("branches.csv", "Floor space (m)", ("Branch", "Pune")) == "m"  # metres stay metres


@pytest.mark.parametrize("name,label,left,right", [
    ("segments.csv", ("Segment", "Alpha"), "Revenue ($bn)", "Cost (USD mn)"),
    ("branches.csv", ("Branch", "Pune"), "Sales (₹ Cr)", "Target (Rs. in lakh)"),
])
def test_figures_in_different_scales_are_never_combined(library, name, label, left, right):
    for operation in ("difference", "compare"):
        with pytest.raises(Refusal) as err:
            _run(library, name, operation=operation, left=_side(*label, left), right=_side(*label, right))
        assert err.value.code == "incompatible_units"


def test_the_same_scale_written_two_ways_still_combines(library):
    plan = {"operation": "difference", "left": _side("Segment", "Alpha", "Cost (USD mn)"),
            "right": _side("Segment", "Alpha", "Grants (USD millions)")}
    result = _run(library, "segments.csv", **plan)
    assert (Decimal(result.value), result.unit) == (Decimal(870), "USD millions")


@pytest.mark.parametrize("sentence,scale", [
    ("(₹ in Cr)", "crores"), ("All figures in USD mn", "millions"), ("($ in bn)", "billions"), ("Figures in INR Lacs", "lakhs"),
])
def test_a_document_declaration_keeps_its_abbreviated_scale(sentence, scale):
    assert [s["scale"] for s in declaration_statements(sentence, "caption")] == [[scale]]


@pytest.mark.parametrize("header", ["Balance (Cr)", "Width (mm)", "Height (m)", "M&A spend (USD)", "Entry (INR Cr/Dr)", "Grants above $10m"])
def test_letters_that_are_not_a_scale_next_to_a_currency_are_left_alone(header):
    assert not _header_units(header)[1]


def test_answer_guards_read_an_indian_grouped_figure_whole():
    text = "Revenue rose to ₹12,34,567 from ₹1,23,456."
    assert [value for _, _, value, _ in direction._figs(text)] == [Decimal(1234567), Decimal(123456)]
    assert multisource._values(text) == {Decimal(1234567), Decimal(123456)}
    assert [m.group(1) for m in completeness._NUM.finditer(text)] == ["12,34,567", "1,23,456"]


class _ScriptedPlanner:
    def __init__(self, plan):
        self.plan = plan

    def generate(self, **_):
        return json.dumps({"table": "T1", **self.plan})


@pytest.mark.parametrize("question,plan", [
    ("How many regions are there?", {"operation": "count"}),
    ("Which region had the highest total Sales?",
     {"operation": "group", "group_by": "Region", "aggregate": "sum", "column": "Sales", "pick": "max"}),
])
def test_an_overall_row_is_never_counted_or_ranked_with_the_rows_it_totals(library, question, plan):
    engine, versions = library
    version = versions["regions.csv"]
    outcome = TableQuery(engine, _ScriptedPlanner(plan), typed_schema=True, combine=True).run(
        question, [version], [], [version])
    assert outcome.status != "answered"
