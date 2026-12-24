"""INT-03: contextual document representation, on invented documents of several shapes.

Header recovery and context attachment are tested three ways: on the pure functions with hand-built rows and blocks, on
`extract_docling` with Docling documents assembled in the test (so the parser's header flags, captions, footnotes and page
geometry are exactly what the test says), and end to end on real DOCX and PDF files through the ingestion pipeline and the
table engine. No model is involved. Expected figures are worked out in the comments, not by the engine."""

from __future__ import annotations

import shutil
import subprocess
from types import SimpleNamespace

import docx
import pytest
from docling_core.types.doc import (
    BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, ProvenanceItem, Size, TableCell, TableData,
)

from docket.core.config import Settings
from docket.documents.parsing.structure import extract_docling
from docket.documents.parsing.table_context import (
    INFERRED_HEADER, attach_context, declared_sentences, infer_header_row, is_declaration,
)
from docket.documents.structure import build
from docket.documents.structure.reader import StructureReader
from docket.intelligence.tables.answer import render
from docket.intelligence.tables.engine import TableEngine
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.units import declared_statements, unit_info


# ---- the pure pieces --------------------------------------------------------------------------------------------------
def _cell(column, value, **extra):
    from docket.documents.parsing.values import derive_value

    cell = {"column": column, "value": value, "value_type": "text", "locator": {"page": 1, "bbox": None}, **extra}
    if derive_value(value):
        cell["derived"] = derive_value(value)
    return cell


def _row(n, *values):
    return {"locator": {"page": 1, "parser_row": n, "part": 0}, "cells": [_cell(i, v) for i, v in enumerate(values)]}


@pytest.mark.parametrize("sentence", [
    "Amounts are in millions of Swiss francs (CHF).",
    "Revenue by line (A$ million)",
    "Passengers by terminal (thousands)",
    "All figures in thousands of euros.",
    "Currency: GBP",
    "Unit: tonnes (t)",
    "(in thousands of dollars)",
    "[$ millions]",
    "USD millions",
    "Figures expressed in Singapore dollars",
])
def test_sentences_that_declare_a_unit_are_declarations(sentence):
    assert is_declaration(sentence)


@pytest.mark.parametrize("sentence", [
    "Net profit was US$412 million for the year.",
    "Overhead of 12% is charged on direct costs.",
    "The committee met in March and approved the plan.",
    "Revenue grew to 3 billion in 2025.",
    "Project years run from April to March.",
    "Staff numbers rose in the Americas.",
    "",
])
def test_sentences_that_only_mention_an_amount_or_a_period_are_not(sentence):
    assert not is_declaration(sentence)


def test_only_the_declaring_sentence_of_a_paragraph_is_kept():
    text = "Spend is shown in millions of Danish krone (DKK). Contingency of 9% applies. Net cost was DKK 14 million."
    assert declared_sentences(text) == ["Spend is shown in millions of Danish krone (DKK)."]


def test_a_numbered_header_row_is_promoted_on_type_contrast_alone():
    rows = [_row(0, "Division", "Alpha", "Beta"), _row(1, "North", "10", "12.5"), _row(2, "South", "4", "7")]
    found = infer_header_row(rows, 3)
    assert found == {"names": ["Division", "Alpha", "Beta"], "numeric_columns": [1, 2]}


def test_a_blank_label_column_title_is_allowed():
    rows = [_row(0, "", "2023 sales", "2024 sales"), _row(1, "North", "10", "12"), _row(2, "South", "4", "7")]
    assert infer_header_row(rows, 3)["names"] == ["", "2023 sales", "2024 sales"]


@pytest.mark.parametrize("rows", [
    [_row(0, "North", "10", "12"), _row(1, "South", "4", "7")],                      # the first row is data
    [_row(0, "Name", "Role", "Site"), _row(1, "Ana", "Pilot", "Oslo"), _row(2, "Bo", "Crew", "Rome")],  # all text
    [_row(0, "Item", "Qty", "Cost"), _row(1, "Unit", "Count", "GBP"), _row(2, "Bolt", "4", "1.5")],  # two header-like rows
    [_row(0, "Totals", "Totals", "Totals"), _row(1, "A", "1", "2")],                  # one cell repeated: a title
    [_row(0, "Item", "n/a", "Cost"), _row(1, "Bolt", "4", "1.5")],                    # a missing-value marker is not a name
    [_row(0, "Item", "Qty", ""), _row(1, "Bolt", "4", "1.5")],                        # a blank name below the label column
    [_row(0, "Item", "2024", "2025"), _row(1, "Bolt", "4", "1.5")],                   # a year is a number
])
def test_ambiguous_or_data_like_first_rows_are_left_alone(rows):
    assert infer_header_row(rows, len(rows[0]["cells"])) is None


def test_one_numeric_column_below_text_headings_is_enough_contrast():
    rows = [_row(0, "Name", "Role", "Years"), _row(1, "Ana", "Pilot", "3"), _row(2, "Bo", "Crew", "5")]
    assert infer_header_row(rows, 3)["numeric_columns"] == [2]


def _blocks(*spec):
    """``("heading", "text")``, ``("paragraph", "text")``, ``("table",)`` ... -> blocks and one empty table per table block."""
    blocks, tables = [], []
    for position, item in enumerate(spec):
        kind = item[0]
        block = {"kind": kind, "parser_label": kind, "text": item[1] if len(item) > 1 else "", "locators": [{"page": 1}],
                 "source_ref": f"#/b/{position}"}
        if kind == "table":
            block["table"] = len(tables)
            tables.append({"columns": [], "rows": []})
        blocks.append(block)
    return blocks, tables


def _origins(table):
    return [(i["basis"], i["cells"][i["block"]]) for i in table.get("preamble", [])]


def test_a_heading_unit_binds_to_the_table_under_it_with_its_source():
    blocks, tables = _blocks(("heading", "Fleet size by type (thousands)"), ("table",))
    attach_context(blocks, tables)
    item = tables[0]["preamble"][0]
    assert (item["basis"], item["block"], item["page"], item["declaration"]) == ("heading", "#/b/0", 1, True)


def test_a_paragraph_between_the_heading_and_the_table_binds_and_other_sentences_do_not():
    blocks, tables = _blocks(
        ("heading", "Grants"), ("paragraph", "Overhead of 7% applies. Amounts are in millions of yen (JPY)."), ("table",),
    )
    attach_context(blocks, tables)
    assert _origins(tables[0]) == [("paragraph", "Amounts are in millions of yen (JPY).")]


def test_a_parser_caption_and_footnote_bind_to_their_table():
    blocks, tables = _blocks(("heading", "Output"), ("table",))
    blocks[1]["captions"] = [("#/texts/9", "Table 4. Output (tonnes)")]
    blocks[1]["footnotes"] = [("#/texts/10", "Figures are in thousands.")]
    attach_context(blocks, tables)
    assert _origins(tables[0]) == [("caption", "Output (tonnes)"), ("footnote", "Figures are in thousands.")]


def test_a_unit_statement_belongs_to_the_first_table_after_it_only():
    blocks, tables = _blocks(("heading", "Budget"), ("paragraph", "Amounts are in thousands of pounds."), ("table",), ("table",))
    attach_context(blocks, tables)
    assert _origins(tables[0]) and not tables[1].get("preamble")


def test_a_heading_unit_is_not_carried_to_the_second_table_of_its_section():
    blocks, tables = _blocks(("heading", "Costs (EUR million)"), ("table",), ("paragraph", "Headcount follows."), ("table",))
    attach_context(blocks, tables)
    assert _origins(tables[0]) == [("heading", "Costs (EUR million)")] and not tables[1].get("preamble")


def test_the_unit_of_the_previous_table_never_leaks_forward():
    blocks, tables = _blocks(
        ("heading", "Revenue (US$ million)"), ("table",), ("heading", "Passengers"), ("table",),
    )
    attach_context(blocks, tables)
    assert tables[0]["preamble"] and not tables[1].get("preamble")


def test_a_statement_in_another_section_is_out_of_reach():
    blocks, tables = _blocks(
        ("heading", "Overview"), ("paragraph", "All figures in thousands of dollars."), ("heading", "Staff"), ("table",),
    )
    attach_context(blocks, tables)
    assert not tables[0].get("preamble")


def test_a_statement_far_above_the_table_is_not_read():
    blocks, tables = _blocks(
        ("heading", "History"), ("paragraph", "Amounts are in millions of euros."),
        *[("paragraph", f"Narrative paragraph {i}.") for i in range(5)], ("table",),
    )
    attach_context(blocks, tables)
    assert not tables[0].get("preamble")


def test_a_declaration_directly_after_a_table_is_ambiguous_and_attached_to_neither():
    blocks, tables = _blocks(("heading", "Plan"), ("table",), ("paragraph", "Amounts are in thousands of pounds."), ("table",))
    attach_context(blocks, tables)
    assert not tables[0].get("preamble") and not tables[1].get("preamble")
    first, second = tables[0]["context_ambiguities"], tables[1]["context_ambiguities"]
    assert first == second and first[0]["text"] == "Amounts are in thousands of pounds."
    assert first[0]["between_tables"] == [0, 1]


def test_a_second_paragraph_between_two_tables_is_the_lead_in_of_the_second():
    blocks, tables = _blocks(
        ("table",), ("paragraph", "Intro text."), ("paragraph", "Amounts are in thousands of pounds."), ("table",),
    )
    attach_context(blocks, tables)
    assert not tables[0].get("preamble") and _origins(tables[1]) == [("paragraph", "Amounts are in thousands of pounds.")]


def test_a_note_below_a_table_belongs_to_that_table_not_the_next_one():
    blocks, tables = _blocks(
        ("heading", "Plan"), ("table",), ("paragraph", "Note: figures are in thousands of pounds."), ("table",),
    )
    attach_context(blocks, tables)
    assert _origins(tables[0]) == [("note", "Note: figures are in thousands of pounds.")]
    assert not tables[1].get("preamble") and not tables[1].get("context_ambiguities")


def test_page_furniture_between_a_heading_and_its_table_does_not_end_the_window():
    blocks, tables = _blocks(("heading", "Grants (GBP thousand)"), ("furniture", "Annual report | page 4"), ("table",))
    attach_context(blocks, tables)
    assert _origins(tables[0]) == [("heading", "Grants (GBP thousand)")]


def test_repeated_identical_headings_each_bind_to_their_own_table_only():
    blocks, tables = _blocks(
        ("heading", "Budget (USD million)"), ("table",), ("heading", "Budget (USD million)"), ("table",),
    )
    attach_context(blocks, tables)
    assert tables[0]["preamble"][0]["block"] == "#/b/0" and tables[1]["preamble"][0]["block"] == "#/b/2"


# ---- units: what is read from the attached declarations ----------------------------------------------------------------
def _table(*declared):
    return {"columns": [], "rows": [], "preamble": [
        {"row": None, "cells": {f"#/b/{i}": text}, "basis": basis, "block": f"#/b/{i}", "page": 2, "declaration": True}
        for i, (basis, text) in enumerate(declared)
    ]}


def _info(table):
    return unit_info(table, {"name": "Y1", "header_path": ["Y1"]}, {"cells": []}, None)


def test_a_heading_unit_gives_currency_and_scale_with_the_document_as_origin():
    info = _info(_table(("heading", "Revenue by stream (US$ million)")))
    assert (info.status, str(info.unit)) == ("stated", "USD millions")
    assert info.sources[0]["origin"] == "preceding heading (#/b/0, page 2)"
    assert info.sources[0]["text"] == "Revenue by stream (US$ million)"


def test_a_sentence_gives_scale_and_currency_name_without_reading_the_other_sentences():
    info = _info(_table(("paragraph", "Amounts are in millions of Japanese yen (JPY).")))
    assert (info.status, str(info.unit)) == ("stated", "JPY millions")
    assert info.sources[0]["origin"].startswith("preceding paragraph")


def test_a_scale_alone_stays_a_scale_alone_and_no_declaration_stays_unknown():
    assert str(_info(_table(("heading", "Passengers by region (millions)"))).unit) == "millions"
    unknown = _info({"columns": [], "rows": []})
    assert (unknown.status, unknown.unit) == ("not_stated", None)


@pytest.mark.parametrize("name", ["Year 1", "Week 12", "Day 3", "2025 year"])
def test_a_numbered_period_in_a_column_name_is_not_a_unit(name):
    table = _table(("paragraph", "Amounts are in millions of yen (JPY)."))
    info = unit_info(table, {"name": name, "header_path": [name]}, {"cells": []}, None)
    assert str(info.unit) == "JPY millions"


def test_a_measure_word_in_a_column_name_still_counts_without_a_number():
    info = unit_info({"columns": [], "rows": []}, {"name": "Average stay days", "header_path": ["Average stay days"]}, {"cells": []}, None)
    assert str(info.unit) == "days"


def test_declarations_that_disagree_are_a_conflict_not_a_choice():
    info = _info(_table(("heading", "Costs (US$ million)"), ("paragraph", "Amounts are in thousands of US dollars.")))
    assert info.status == "conflict" and info.unit is None and any("scale" in c for c in info.conflicts)


def test_prefixed_dollar_signs_are_not_read_as_us_dollars():
    assert str(_info(_table(("heading", "Sales (A$ million)"))).unit) == "AUD millions"
    assert str(_info(_table(("heading", "Sales (S$ thousand)"))).unit) == "SGD thousands"


def test_the_percent_of_an_unrelated_sentence_is_never_the_unit():
    blocks, tables = _blocks(("heading", "H"), ("paragraph", "Overhead of 12% is charged on direct costs."), ("table",))
    attach_context(blocks, tables)
    assert not tables[0].get("preamble")
    mixed = declared_statements(_table(("paragraph", "Amounts are in millions of yen (JPY).")))[0]
    assert mixed["percent"] is False and mixed["currency"] == ["JPY"] and mixed["scale"] == ["millions"]


# ---- extract_docling on assembled Docling documents -------------------------------------------------------------------
def _grid(doc, page, rows, *, top, bottom, flagged=False, left=50, width=300):
    """A Docling table whose cells sit in equal columns between ``top`` and ``bottom`` (points from the page foot)."""
    cols = len(rows[0])
    step = (bottom - top) / len(rows) if bottom > top else (top - bottom) / len(rows)
    cells = []
    for r, row in enumerate(rows):
        for c, text in enumerate(row):
            hi = max(top, bottom) - r * step
            box = BoundingBox(l=left + c * width / cols, r=left + (c + 1) * width / cols - 4, t=hi, b=hi - step + 2,
                              coord_origin=CoordOrigin.BOTTOMLEFT)
            cells.append(TableCell(
                text=text, start_row_offset_idx=r, end_row_offset_idx=r + 1, start_col_offset_idx=c, end_col_offset_idx=c + 1,
                row_span=1, col_span=1, column_header=bool(flagged and r == 0), bbox=box,
            ))
    data = TableData(num_rows=len(rows), num_cols=cols, table_cells=cells)
    prov = ProvenanceItem(page_no=page, charspan=(0, 0), bbox=BoundingBox(
        l=left, r=left + width, t=max(top, bottom), b=min(top, bottom), coord_origin=CoordOrigin.BOTTOMLEFT))
    return data, prov


def _document(pages=1):
    doc = DoclingDocument(name="t")
    for number in range(1, pages + 1):
        doc.add_page(page_no=number, size=Size(width=600, height=800))
    return doc


def _two_pages():
    return _document(2)


def _add_table(doc, rows, page=1, top=600, bottom=300, flagged=False, caption=None):
    data, prov = _grid(doc, page, rows, top=top, bottom=bottom, flagged=flagged)
    return doc.add_table(data=data, prov=prov, caption=caption)


HEAD = ["Category", "Year 1", "Year 2"]
BODY = [["Staff", "40.0", "42.5"], ["Travel", "6.5", "7.0"], ["Supplies", "3.0", "2.5"]]


def test_unflagged_header_row_is_promoted_and_nothing_is_lost():
    doc = _document(1)
    doc.add_heading("Programme costs", level=1)
    doc.add_text(label=DocItemLabel.TEXT, text="Amounts are in millions of Korean won (KRW). Fieldwork starts in May.")
    _add_table(doc, [HEAD, *BODY])
    table = extract_docling(doc)["tables"][0]
    assert table["header_basis"] == INFERRED_HEADER
    assert [c["name"] for c in table["columns"]] == HEAD
    assert [[c["value"] for c in r["cells"]] for r in table["rows"]] == BODY
    assert [c["value"] for c in table["header_inference"]["cells"]] == HEAD   # the original cells stay recoverable
    assert table["header_inference"]["row"]["parser_row"] == 0
    assert table["parts"][0]["inferred_header"]["locator"]["parser_row"] == 0
    assert table["parts"][0]["header"] == "printed"
    assert [i["cells"][i["block"]] for i in table["preamble"]] == ["Amounts are in millions of Korean won (KRW)."]


def test_a_numeric_first_row_is_not_promoted():
    doc = _document(1)
    _add_table(doc, [["Staff", "40.0", "42.5"], *BODY[1:]])
    table = extract_docling(doc)["tables"][0]
    assert table["header_basis"] == "none" and [c["name"] for c in table["columns"]][0] == "Column 1"
    assert len(table["rows"]) == 3


def test_a_table_of_text_only_is_not_promoted():
    doc = _document(1)
    _add_table(doc, [["Name", "Role"], ["Ana", "Pilot"], ["Bo", "Crew"]])
    assert extract_docling(doc)["tables"][0]["header_basis"] == "none"


def test_a_flagged_header_is_untouched_by_inference():
    doc = _document(1)
    _add_table(doc, [HEAD, *BODY], flagged=True)
    table = extract_docling(doc)["tables"][0]
    assert table["header_basis"] == "parser_column_header" and "header_inference" not in table


def test_a_header_printed_again_on_the_next_page_is_not_a_data_row():
    doc = _two_pages()
    _add_table(doc, [HEAD, *BODY], page=1, top=700, bottom=60)
    _add_table(doc, [HEAD, ["Rent", "9.0", "9.5"], ["Power", "2.5", "2.75"]], page=2, top=760, bottom=500)
    tables = extract_docling(doc)["tables"]
    assert len(tables) == 1 and tables[0]["header_basis"] == INFERRED_HEADER
    assert [r["cells"][0]["value"] for r in tables[0]["rows"]] == ["Staff", "Travel", "Supplies", "Rent", "Power"]
    assert tables[0]["parts"][1]["repeated_header"]["cells"][0]["value"] == "Category"
    assert tables[0]["parts"][1]["header"] == "printed"


def test_a_continuation_without_any_header_carries_on_the_same_columns():
    doc = _two_pages()
    _add_table(doc, [HEAD, *BODY], page=1, top=700, bottom=60)
    _add_table(doc, [["Rent", "9.0", "9.5"], ["Power", "2.5", "2.75"]], page=2, top=760, bottom=500)
    tables = extract_docling(doc)["tables"]
    assert len(tables) == 1 and len(tables[0]["rows"]) == 5
    assert tables[0]["continuation_basis"].startswith("next page, same column positions")


def test_a_table_that_only_looks_like_a_continuation_is_not_joined_when_it_has_its_own_header():
    doc = _two_pages()
    _add_table(doc, [HEAD, *BODY], page=1, top=700, bottom=60)
    _add_table(doc, [["Region", "Q1", "Q2"], ["North", "1.0", "2.0"], ["South", "3.0", "4.0"]], page=2, top=760, bottom=500)
    tables = extract_docling(doc)["tables"]
    assert len(tables) == 2 and tables[1]["header_basis"] == INFERRED_HEADER
    assert [c["name"] for c in tables[1]["columns"]] == ["Region", "Q1", "Q2"]


def test_a_caption_item_attached_to_the_table_is_read_once():
    doc = _document(1)
    caption = doc.add_text(label=DocItemLabel.CAPTION, text="Table 3. Costs (EUR thousand)")
    _add_table(doc, [HEAD, *BODY], caption=caption)
    table = extract_docling(doc)["tables"][0]
    assert [(i["basis"], i["cells"][i["block"]]) for i in table["preamble"]] == [("caption", "Costs (EUR thousand)")]


def test_two_tables_with_a_unit_between_them_leave_the_unit_unassigned():
    doc = _document(1)
    doc.add_heading("Plan", level=1)
    _add_table(doc, [HEAD, *BODY], top=700, bottom=500)
    doc.add_text(label=DocItemLabel.TEXT, text="Amounts are in thousands of Swiss francs.")
    _add_table(doc, [["Item", "A", "B"], ["x", "1", "2"], ["y", "3", "4"]], top=400, bottom=200)
    tables = extract_docling(doc)["tables"]
    assert not any(t.get("preamble") for t in tables)
    assert tables[0]["context_ambiguities"] == tables[1]["context_ambiguities"] != []


# ---- end to end: real files, the ingestion pipeline and the table engine -----------------------------------------------
@pytest.fixture()
def lib(env: SimpleNamespace, monkeypatch) -> SimpleNamespace:
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    store = env.pipeline._evidence_manager.store
    monkeypatch.setattr(env.pipeline._parser, "_capture_structure", True)
    env.engine = TableEngine(env.session_factory, store, unit_provenance=False)
    env.reader = StructureReader(env.session_factory, store)
    env.store = store

    def ingest() -> list[str]:
        from sqlalchemy import select

        from docket.core.db.models import EvidenceVersion, VersionStatus

        result = env.pipeline.run_ingestion_for_source(env.source.id)
        assert result.files_failed == 0, [f.error for f in result.file_results]
        with env.session_factory() as session:
            return list(session.execute(select(EvidenceVersion.id).where(EvidenceVersion.status == VersionStatus.READY)).scalars())

    env.ingest = ingest
    return env


def _write_report(lib, name):
    """A DOCX with three tables whose units are stated three different ways (heading, lead-in sentence, nowhere)."""
    document = docx.Document()
    document.add_heading("Mareva Ferries Annual Report", 0)
    document.add_paragraph("Chair's note. Profit was EUR 88 million in the year.")
    document.add_heading("Routes carried (thousands)", 1)
    table = document.add_table(rows=4, cols=2)
    for r, row in enumerate([["Route", "Passengers"], ["Harbour", "120.5"], ["Island", "80.25"], ["Coast", "40"]]):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    document.add_heading("Fleet cost", 1)
    document.add_paragraph("Amounts are in millions of euros (EUR). Fuel prices are volatile.")
    table = document.add_table(rows=3, cols=2)
    for r, row in enumerate([["Vessel", "Cost"], ["Aria", "12.5"], ["Brio", "24.8"]]):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    document.add_heading("Crew", 1)
    table = document.add_table(rows=3, cols=2)
    for r, row in enumerate([["Rank", "Headcount"], ["Master", "6"], ["Mate", "9"]]):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    document.save(str(lib.folder / name))


def _tables(lib, versions, name):
    for record in lib.engine.records(versions).values():
        if record["identity"]["file_name"] == name:
            return record["tables"]
    raise AssertionError(name)


def test_an_inherited_unit_is_shown_in_the_answer_and_its_source_is_recorded(lib):
    _write_report(lib, "mareva.docx")
    versions = lib.ingest()
    routes, fleet, crew = _tables(lib, versions, "mareva.docx")
    # 120.5 + 80.25 + 40 = 240.75 thousand passengers; 12.5 + 24.8 = 37.3 million euros
    first = lib.engine.execute({"table": routes["id"], "operation": "sum", "column": "Passengers"}, versions)
    assert first.value == "240.75" and first.unit == "thousands"
    assert "240.75 thousands" in render(first)
    second = lib.engine.execute({"table": fleet["id"], "operation": "sum", "column": "Cost"}, versions)
    assert second.value == "37.3" and second.unit == "EUR millions"
    assert "37.3 EUR millions" in render(second)
    info = second.operands[0].unit_info
    assert info["status"] == "stated" and info["sources"][0]["text"] == "Amounts are in millions of euros (EUR)."
    assert info["sources"][0]["origin"].startswith("preceding paragraph")
    assert any("stated in the source as 'Amounts are in millions of euros (EUR).'" in n for n in second.notes)


def test_a_table_with_no_declaration_stays_unitless_even_beside_tables_that_have_one(lib):
    _write_report(lib, "mareva.docx")
    versions = lib.ingest()
    crew = _tables(lib, versions, "mareva.docx")[2]
    assert not crew.get("preamble")
    result = lib.engine.execute({"table": crew["id"], "operation": "sum", "column": "Headcount"}, versions)
    assert result.value == "15" and result.unit in (None, "no stated unit")
    assert "thousand" not in render(result) and "million" not in render(result)


def test_an_unrelated_amount_in_the_chair_note_gives_no_unit_to_the_first_table(lib):
    _write_report(lib, "mareva.docx")
    versions = lib.ingest()
    routes = _tables(lib, versions, "mareva.docx")[0]
    sources = [s for i in routes["preamble"] for s in declared_statements({"preamble": [i]})]
    assert all(s["currency"] == [] for s in sources)  # "EUR 88 million" is in a paragraph above the heading


def test_conflicting_declarations_refuse_the_calculation_rather_than_choose(lib):
    document = docx.Document()
    document.add_heading("Warehouse stock (units in thousands)", 1)
    document.add_paragraph("Figures are in millions of units.")
    table = document.add_table(rows=3, cols=2)
    for r, row in enumerate([["Bay", "Stock"], ["A", "4"], ["B", "5"]]):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    document.save(str(lib.folder / "stock.docx"))
    versions = lib.ingest()
    stock = _tables(lib, versions, "stock.docx")[0]
    with pytest.raises(Refusal) as caught:
        lib.engine.execute({"table": stock["id"], "operation": "sum", "column": "Stock"}, versions)
    assert caught.value.code == "incompatible_units"


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice is needed to make the PDF")
def test_a_real_pdf_with_no_flagged_header_gets_its_header_and_unit(lib, tmp_path):
    source = tmp_path / "make"
    source.mkdir()
    document = docx.Document()
    document.add_heading("Harbourview roads programme", 1)
    document.add_paragraph("Figures are in thousands of euros (EUR). Works run from January to December. Contingency of 8% applies.")
    rows = [["Item", "FY1", "FY2", "FY3"], ["Resurfacing", "410.5", "380.0", "395.5"], ["Signage", "52.0", "48.5", "50.0"],
            ["Drainage", "120.0", "131.5", "118.0"]]
    table = document.add_table(rows=4, cols=4)
    table.style = "Table Grid"
    for r, row in enumerate(rows):
        for c, value in enumerate(row):
            table.cell(r, c).text = value
    document.save(str(source / "roads.docx"))
    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(lib.folder), str(source / "roads.docx")],
                   check=True, capture_output=True, timeout=180)
    versions = lib.ingest()
    table = _tables(lib, versions, "roads.pdf")[0]
    assert [c["name"] for c in table["columns"]] == ["Item", "FY1", "FY2", "FY3"]
    assert table["header_basis"] in (INFERRED_HEADER, "parser_column_header")   # whichever the parser decided, the header is real
    # 410.5 + 52.0 + 120.0 = 582.5 thousand euros in FY1
    result = lib.engine.execute({"table": table["id"], "operation": "sum", "column": "FY1"}, versions)
    assert result.value == "582.5" and result.unit == "EUR thousands"
    assert "582.5 EUR thousands" in render(result)


# ---- stored structures built by an earlier builder are named, not silently kept ---------------------------------------
def test_a_record_from_an_earlier_builder_is_reported_stale_with_a_reason():
    assert build.stale_reason({"builder_version": build.BUILDER_VERSION}) is None
    reason = build.stale_reason({"builder_version": "3"})
    assert reason and "built by structure builder 3" in reason and "INT-03" in reason
    assert build.stale_reason({"kind": "document"}) is not None  # no version recorded at all


def test_the_doctor_lists_stale_document_structures(lib, tmp_path):
    import json

    from docket.knowledge.evidence.structure_store import structure_path
    from docket.documents.parsing.structure import SCHEMA_VERSION
    from docket.operations.doctor import structure_check

    path = structure_path(lib.store, "ev_old", SCHEMA_VERSION)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"kind": "document", "builder_version": "3", "identity": {"evidence_version_id": "ev_old"}}))
    settings = SimpleNamespace(evidence_store_path=lib.store.root)
    check = structure_check(settings)
    assert check.status == "WARN" and "1 stored document structure" in check.detail and "structure-rebuild" in check.fix
    assert build.stale_version_ids(lib.store) == ["ev_old"]
