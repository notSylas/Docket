"""Totals over real PDF tables: header recovery (single, grouped, repeated on a continuation page), row verification against the
page, total/subtotal rows, units from nearby prose. Generated PDFs (tests/fixtures/pdf_totals), real Docling parse, real table
engine, no model. Every acceptance has a refusing counterpart."""

from __future__ import annotations

import os
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace

import pytest
from alembic import command
from alembic.config import Config
from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.engine import get_engine, get_session_factory
from docket.core.db.models import EvidenceVersion
from docket.knowledge.evidence.manager import EvidenceManager
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.manager import IndexManager
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.documents.parsing.docling_wrapper import DoclingParser
from docket.documents.parsing.recipes import docling_recipe
from docket.documents.ingestion.pipeline import IngestionPipeline
from docket.knowledge.sources.manager import SourceManager
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan

FIXTURES = Path(__file__).resolve().parents[2] / "fixtures" / "pdf_totals"
WORKER = Path(__file__).resolve().parents[3]
NAMES = ["totals", "subtotals", "repeated_totals", "grouped", "grouped_header_unflagged", "grouped_continued", "continued",
         "continued_noheader_repeat", "units_caption", "ambiguous"]


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    root = tmp_path_factory.mktemp("pdf-totals")
    docs = root / "docs"
    docs.mkdir()
    for name in NAMES:
        (docs / f"{name}.pdf").write_bytes((FIXTURES / f"{name}.pdf").read_bytes())
    config = Config(str(WORKER / "alembic.ini"))
    config.set_main_option("script_location", str(WORKER / "src" / "docket" / "core" / "db" / "migrations"))
    config.set_main_option("sqlalchemy.url", f"sqlite:///{root / 'docket.sqlite3'}")
    command.upgrade(config, "head")
    engine = get_engine(root / "docket.sqlite3")
    sessions = get_session_factory(engine)
    for sub in ("objects", "manifests", "quarantine", "trash"):
        (root / "evidence_store" / sub).mkdir(parents=True)
    store = ContentAddressedStore(root / "evidence_store")
    settings = Settings(structured_evidence=True)
    parser = DoclingParser(generate_page_images=False, capture_structure=True)
    index = IndexManager(FtsIndexWriter(engine), LanceIndexWriter(root / "lancedb"), FakeInferenceGateway())
    pipeline = IngestionPipeline(
        session_factory=sessions, evidence_manager=EvidenceManager(store, sessions), parser=parser, index_manager=index,
        chunk_recipe=docling_recipe(settings, parser.parser_name, parser.parser_version), settings=settings)
    source = SourceManager(sessions).register_source(docs)
    assert pipeline.run_ingestion_for_source(source.id).files_failed == 0
    with sessions() as session:
        ids = {Path(v.file_path).stem: v.id for v in session.execute(select(EvidenceVersion)).scalars()}
    return SimpleNamespace(ids=ids, engine=TableEngine(sessions, store))


def table_of(lib, name, index=0):
    vid = lib.ids[name]
    records = lib.engine.records({vid})
    return vid, records, next(iter(records.values()))["tables"][index]


def run(lib, name, plan, index=0):
    vid, records, table = table_of(lib, name, index)
    return lib.engine.execute(parse_plan({**plan, "table": table["id"]}), {vid}, records=records)


def total(column, filters=()):
    return {"operation": "sum", "column": column, "filters": list(filters)}


def refusal_of(lib, name, plan, index=0) -> Refusal:
    with pytest.raises(Refusal) as caught:
        run(lib, name, plan, index)
    return caught.value


# ---- header recovery -------------------------------------------------------------------------------------------------------
def test_grouped_header_that_the_parser_did_not_flag_is_recovered_and_summed(lib):
    _, _, table = table_of(lib, "grouped_header_unflagged")
    assert table["header_basis"] == "inferred_type_contrast"
    assert [c["name"] for c in table["columns"]] == ["Region"] + [f"Revenue (GBP thousands) / Q{i}" for i in range(1, 5)]
    assert table["header_inference"]["rows"] and len(table["header_inference"]["rows"]) == 2
    result = run(lib, "grouped_header_unflagged", total("Revenue (GBP thousands) / Q1"))
    assert Decimal(result.value) == Decimal("1786") and result.answer_status == "complete"
    assert len(result.operands) == 4 and all(o.locator["page"] == 1 and o.locator["bbox"] for o in result.operands)
    assert {o.original for o in result.operands} == {"400", "431", "462", "493"}  # operand provenance, exact figures


def test_a_header_with_no_structural_evidence_is_refused(lib):
    _, _, table = table_of(lib, "ambiguous")
    assert table["header_basis"] == "none"
    refusal = refusal_of(lib, "ambiguous", total("Column 2"))
    assert refusal.code == "unverified_data" and "headings are not known" in refusal.message


# ---- continuation ----------------------------------------------------------------------------------------------------------
def test_grouped_header_printed_again_on_the_next_page_is_not_data(lib):
    _, _, table = table_of(lib, "grouped_continued")
    assert len(table["rows"]) == 50 and len(table["parts"]) == 2
    assert table["parts"][1]["header"] == "printed"
    assert not any(r["cells"][0]["value"] in ("Account", "") for r in table["rows"])
    result = run(lib, "grouped_continued", total("Revenue (GBP thousands) / Q1"))
    assert Decimal(result.value) == Decimal("6275")  # 101 + ... + 150


def test_flagged_header_repeated_on_a_continuation_page(lib):
    assert Decimal(run(lib, "continued", total("Sales")).value) == Decimal("6275")


def test_a_continuation_page_without_its_own_header_is_refused_for_a_sum_but_not_for_a_row(lib):
    refusal = refusal_of(lib, "continued_noheader_repeat", total("Sales"))
    assert refusal.code == "unverified_data" and "carried over from an earlier page" in refusal.message
    row = run(lib, "continued_noheader_repeat", {"operation": "lookup", "columns": ["Sales"],
                                                  "filters": [{"column": "Entry", "op": "eq", "value": "Entry 07"}]})
    assert row.operands[0].original == "107"


# ---- verification against the page (a header's descender must not make the first row disagree) ------------------------------
def test_first_row_under_a_header_with_descenders_is_verified(lib):
    result = run(lib, "units_caption", total("Year 1"))
    assert Decimal(result.value) == Decimal("70") and result.answer_status == "complete"


# ---- units from nearby prose -----------------------------------------------------------------------------------------------
def test_unit_stated_in_the_sentence_above_the_table_is_attached_to_the_operands(lib):
    result = run(lib, "units_caption", total("Year 2"))
    assert Decimal(result.value) == Decimal("70")
    assert any("millions of yen" in n for n in result.notes)
    assert all("JPY" in str(o.unit) for o in result.operands)


def test_unit_in_the_caption_parenthesis(lib):
    result = run(lib, "subtotals", {"operation": "lookup", "columns": ["Amount"],
                                    "filters": [{"column": "Item", "op": "eq", "value": "Grand total"}]})
    assert result.operands[0].unit == "USD"


# ---- total rows, subtotals, repeated totals, duplicate accounting ---------------------------------------------------------
def test_a_plain_sum_over_a_table_with_a_total_row_is_refused_as_double_counting(lib):
    refusal = refusal_of(lib, "totals", total("Q1"))
    assert refusal.code == "summary_rows" and "count values twice" in refusal.message


def test_the_printed_total_row_can_be_read_and_equals_the_sum_of_the_detail_rows(lib):
    printed = run(lib, "totals", {"operation": "lookup", "columns": ["Q1"], "filters": [{"column": "Line", "op": "eq", "value": "Total"}]})
    assert printed.operands[0].original == "230"
    detail = run(lib, "totals", total("Q1", [{"column": "Line", "op": "ne", "value": "Total"}]))
    assert Decimal(detail.value) == Decimal("230") and len(detail.operands) == 3


def test_subtotals_are_never_added_to_their_detail_rows(lib):
    refusal = refusal_of(lib, "subtotals", total("Amount", [{"column": "Item", "op": "ne", "value": "Grand total"}]))
    assert refusal.code == "summary_rows" and "subtotal" in refusal.message  # still holds the subtotal lines
    details = ["Staff - Salaries", "Staff - Benefits", "Plant - Rent", "Plant - Power"]
    result = run(lib, "subtotals", total("Amount", [{"column": "Item", "op": "in", "values": details}]))
    assert Decimal(result.value) == Decimal("950")  # equals the printed grand total: nothing counted twice


def test_a_label_printed_in_several_places_is_ambiguous_not_guessed(lib):
    refusal = refusal_of(lib, "repeated_totals", {"operation": "lookup", "columns": ["Jan"],
                                                  "filters": [{"column": "Block", "op": "eq", "value": "Total"}]})
    assert refusal.code == "ambiguous_row"
    assert refusal_of(lib, "repeated_totals", total("Jan")).code == "summary_rows"
    detail = run(lib, "repeated_totals", total("Jan", [{"column": "Block", "op": "ne", "value": "Total"}]))
    assert Decimal(detail.value) == Decimal("47")  # 10 + 12 + 20 + 5
