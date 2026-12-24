"""Native document chunking: sections, tables, pages and boxes taken from the parser's document tree instead of its
Markdown. Built on `DoclingDocument`s assembled in memory (no conversion, no model, no network)."""

from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

pytest.importorskip("docling_core")
from docling_core.types.doc import (  # noqa: E402
    BoundingBox, CoordOrigin, DocItemLabel, DoclingDocument, ProvenanceItem, Size, TableCell, TableData,
)

from docket.core.config import Settings  # noqa: E402
from docket.documents.parsing.chunker import chunk_document  # noqa: E402
from docket.documents.parsing.native_chunker import heading_paths, native_sections  # noqa: E402
from docket.documents.parsing.recipes import ChunkRecipe, NATIVE_DOCUMENT, docling_recipe  # noqa: E402
from docket.documents.parsing.structure import extract_docling  # noqa: E402
from docket.documents.structure.build import assemble  # noqa: E402
from docket.documents.structure.passages import StoredChunk, link_document  # noqa: E402

RECIPE = ChunkRecipe(chunk_size=200, overlap=20, splitter="test", parser_name="docling", parser_version="x")


def _prov(page, top, left=10.0):
    return ProvenanceItem(
        page_no=page, charspan=(0, 1),
        bbox=BoundingBox(l=left, t=top, r=left + 200, b=top + 10, coord_origin=CoordOrigin.TOPLEFT))


def _cell(text, r, c, rs=1, cs=1, **flags):
    return TableCell(text=text, start_row_offset_idx=r, end_row_offset_idx=r + rs, start_col_offset_idx=c,
                     end_col_offset_idx=c + cs, row_span=rs, col_span=cs, **flags)


def _word_like() -> DoclingDocument:
    """A Word document: headings carry their parent (levels 1..4), one table with spanning header cells."""
    d = DoclingDocument(name="word")
    h1 = d.add_heading("Acme Annual Report", level=1)
    h2 = d.add_heading("1. Results", level=2, parent=h1)
    h3 = d.add_heading("1.1 Revenue", level=3, parent=h2)
    cells = [
        _cell("Region", 0, 0, rs=2, column_header=True), _cell("Revenue", 0, 1, cs=2, column_header=True),
        _cell("Q1", 1, 1, column_header=True), _cell("Q2", 1, 2, column_header=True),
        _cell("Northern", 2, 0, row_header=True), _cell("412", 2, 1), _cell("438", 2, 2),
        _cell("Southern", 3, 0, row_header=True), _cell("389", 3, 1), _cell("401", 3, 2),
    ]
    d.add_table(data=TableData(table_cells=cells, num_rows=4, num_cols=3), parent=h3)
    h4 = d.add_heading("1.1.1 Northern detail", level=4, parent=h3)
    d.add_text(DocItemLabel.TEXT, "Northern grew strongly.", parent=h4)
    d.add_heading("2. Outlook", level=2, parent=h1)
    return d


def _pdf_like() -> DoclingDocument:
    """A PDF: every heading at one level directly under the body; positions and pages present."""
    d = DoclingDocument(name="pdf")
    d.add_page(page_no=1, size=Size(width=600, height=800))
    d.add_page(page_no=2, size=Size(width=600, height=800))
    d.add_heading("Acme Annual Report", level=1, prov=_prov(1, 10))
    d.add_heading("1. Results", level=1, prov=_prov(1, 40))
    d.add_text(DocItemLabel.TEXT, "Revenue grew.", prov=_prov(1, 70))
    d.add_heading("1.1 Revenue", level=1, prov=_prov(1, 100))
    d.add_text(DocItemLabel.TEXT, "Northern grew strongly.", prov=_prov(2, 20))
    d.add_heading("2. Outlook", level=1, prov=_prov(2, 60))
    d.add_text(DocItemLabel.TEXT, "Next year looks steady.", prov=_prov(2, 90))
    return d


def test_flag_default_is_off_and_the_recipe_carries_it():
    assert Settings().native_document_chunking is False
    off = docling_recipe(Settings(), "docling", "1")
    on = docling_recipe(Settings(native_document_chunking=True), "docling", "1")
    assert NATIVE_DOCUMENT not in off.splitter and on.splitter.endswith(NATIVE_DOCUMENT)
    assert off.id != on.id  # files read the two ways are never taken for one another


def test_extraction_without_the_flag_is_unchanged_and_with_it_only_adds_tree_keys():
    doc = _word_like()
    plain, native = extract_docling(doc), extract_docling(doc, native=True)
    assert all("parent_ref" not in b and "table_content" not in b for b in plain["blocks"])
    stripped = [{k: v for k, v in b.items() if k not in ("parent_ref", "table_content")} for b in native["blocks"]]
    assert stripped == plain["blocks"] and native["tables"] == plain["tables"] and native["sections"] == plain["sections"]


def test_word_hierarchy_is_followed_to_any_depth():
    body = extract_docling(_word_like(), native=True)
    paths = sorted(heading_paths(body).values(), key=len)
    assert ["Acme Annual Report", "1. Results", "1.1 Revenue", "1.1.1 Northern detail"] in paths
    sections = native_sections(body)
    assert [s.heading for s in sections] == [
        "Acme Annual Report", "1. Results", "1.1 Revenue", "1.1.1 Northern detail", "2. Outlook"]
    deepest = next(s for s in sections if s.heading == "1.1.1 Northern detail")
    assert deepest.heading_path == ["Acme Annual Report", "1. Results", "1.1 Revenue", "1.1.1 Northern detail"]
    assert deepest.raw.startswith("##### 1.1.1 Northern detail")
    # the Markdown reading stops at three '#' (Docling writes level n as n+1 '#'): level 3 and below are no boundary there
    markdown = "\n\n".join(f"{'#' * (lvl + 1)} {t}" for t, lvl in [("A", 1), ("B", 2), ("C", 3), ("D", 4)])
    assert [u.heading for u in chunk_document(markdown, RECIPE)[0]] == ["A", "B"]


def test_flat_pdf_headings_nest_by_numbering_under_the_document_title():
    body = extract_docling(_pdf_like(), native=True)
    paths = {p[-1]: p for p in heading_paths(body).values()}
    assert paths["1.1 Revenue"] == ["Acme Annual Report", "1. Results", "1.1 Revenue"]
    assert paths["2. Outlook"] == ["Acme Annual Report", "2. Outlook"]
    assert paths["Acme Annual Report"] == ["Acme Annual Report"]


def test_a_caption_the_layout_model_called_a_heading_does_not_cut_a_section():
    d = DoclingDocument(name="cap")
    d.add_heading("Report", level=1)
    d.add_heading("1. Terms", level=1)
    d.add_heading("2. Fees", level=1)
    d.add_heading("Table 2: Payment terms", level=1)
    d.add_text(DocItemLabel.TEXT, "Net 30.")
    sections = native_sections(extract_docling(d, native=True))
    assert [s.heading for s in sections] == ["Report", "1. Terms", "2. Fees"]
    assert "Table 2: Payment terms" in sections[-1].raw and "Net 30." in sections[-1].raw


def test_table_is_written_from_its_cell_grid_and_links_to_its_chunks():
    body = extract_docling(_word_like(), native=True)
    [section] = [s for s in native_sections(body) if s.heading == "1.1 Revenue"]
    rows = [line for line in section.raw.split("\n") if line.startswith("|")]
    assert rows[0] == "| Region | Revenue - Q1 | Revenue - Q2 |"
    assert any(r == "| Northern | 412 | 438 |" for r in rows) and any(r == "| Southern | 389 | 401 |" for r in rows)
    units, chunks = chunk_document("", RECIPE, native=native_sections(body))
    stored = [StoredChunk(f"c{i}", c.ordinal, c.text, {}) for i, c in enumerate(chunks)]
    record = assemble({"evidence_version_id": "ev1"}, "document", body)
    link_document(record, stored)
    [table] = record["tables"]
    assert [row["coverage"] for row in table["rows"]] == [1.0, 1.0]  # every row found in the chunks that were written
    assert all(row["passages"] for row in table["rows"])


def test_a_row_cut_by_a_page_break_is_written_as_its_fragments():
    body = {
        "blocks": [
            {"kind": "heading", "text": "Parts", "locators": [{"page": 1, "bbox": None}], "source_ref": "#/texts/0"},
            {"kind": "table", "text": "", "table": 0, "locators": [], "source_ref": "#/tables/0"},
        ],
        "sections": [], "tables": [{
            "columns": [{"index": 0, "name": "Part", "header_path": ["Part"]},
                        {"index": 1, "name": "Description", "header_path": ["Description"]}],
            "header_basis": "parser_column_header",
            "rows": [{"locator": {"page": 1, "parser_row": 1}, "continued": [{"page": 2}],
                      "cells": [{"column": 0, "value": "PN-1"},
                                {"column": 1, "value": "Valve type", "continuation": [{"value": "seven"}],
                                 "joined_value": "Valve type seven"}]}],
        }],
    }
    [section] = native_sections(body)
    lines = [ln for ln in section.raw.split("\n") if ln]
    assert "| PN-1 | Valve type |" in lines and "|  | seven |" in lines
    assert lines.index("<!--PAGE:2-->") < lines.index("|  | seven |")
    # the headings are written again just before the cut-off words, whichever chunk boundary falls there
    assert lines[lines.index("|  | seven |") - 1] == "| Part | Description |"


def test_pages_and_boxes_come_from_the_parser_not_from_text_matching():
    body = extract_docling(_pdf_like(), native=True)
    sections = native_sections(body)
    units, chunks = chunk_document("", RECIPE, native=sections)
    pages = {c.heading: (c.page_start, c.page_end) for c in chunks}
    assert pages["1. Results"] == (1, 1) and pages["1.1 Revenue"] == (1, 2) and pages["2. Outlook"] == (2, 2)
    unit = next(u for u in units if u.heading == "1.1 Revenue")
    locator = json.loads(unit.locator_json)
    assert locator["heading_path"] == ["Acme Annual Report", "1. Results", "1.1 Revenue"]
    regions = {(r["kind"], r["page"]): r["bbox"] for r in locator["regions"]}
    assert set(regions) == {("text", 1), ("text", 2)}
    assert regions["text", 1]["t"] == 100.0 and regions["text", 2]["t"] == 20.0 and regions["text", 1]["origin"] == "TOPLEFT"


def test_cell_text_the_parser_lists_again_is_not_repeated_as_a_paragraph():
    d = DoclingDocument(name="cells")
    d.add_heading("Report", level=1)
    cells = [_cell("A", 0, 0, column_header=True), _cell("B", 0, 1, column_header=True), _cell("1", 1, 0), _cell("2", 1, 1)]
    table = d.add_table(data=TableData(table_cells=cells, num_rows=2, num_cols=2))
    group = d.add_group(name="cell", parent=table)
    d.add_text(DocItemLabel.TEXT, "Stray cell text", parent=group)
    body = extract_docling(d, native=True)
    assert any(b.get("table_content") for b in body["blocks"])
    [section] = native_sections(body)
    assert "Stray cell text" not in section.raw


def test_the_same_document_gives_the_same_chunks_every_time():
    runs = []
    for _ in range(2):
        body = extract_docling(_word_like(), native=True)
        units, chunks = chunk_document("", RECIPE, native=native_sections(body))
        runs.append(([(u.heading, u.text, u.locator_json) for u in units],
                     [(c.ordinal, c.text, c.content_hash, c.page_start) for c in chunks]))
    assert runs[0] == runs[1]


def test_without_the_native_argument_chunking_is_exactly_the_markdown_path():
    markdown = "## A\n\ntext one\n\n### B\n\ntext two\n\n| x | y |\n|---|---|\n| 1 | 2 |\n"
    assert chunk_document(markdown, RECIPE) == chunk_document(markdown, RECIPE, native=None)
    units, _ = chunk_document(markdown, RECIPE)
    assert all("regions" not in (u.locator_json or "") for u in units)


def _pipeline(flag: bool):
    from docket.documents.ingestion.pipeline import IngestionPipeline

    return SimpleNamespace(_settings=SimpleNamespace(native_document_chunking=flag)), IngestionPipeline._chunk_document


@pytest.mark.parametrize("flag", [False, True])
def test_pipeline_uses_the_tree_only_when_the_flag_is_on_and_falls_back_otherwise(flag):
    me, method = _pipeline(flag)
    markdown = "## A\n\nbody text\n"
    parsed = SimpleNamespace(structure=extract_docling(_word_like(), native=True))
    units, _ = method(me, markdown, RECIPE, parsed)
    assert ([u.heading for u in units] == ["Acme Annual Report", "1. Results", "1.1 Revenue", "1.1.1 Northern detail",
                                           "2. Outlook"]) is flag
    # no tree kept by the parse (capture failed, or a plain fake): the Markdown is read whatever the flag says
    units, _ = method(me, markdown, RECIPE, SimpleNamespace(structure=None))
    assert [u.heading for u in units] == ["A"]
    broken = SimpleNamespace(structure={"blocks": [{"nonsense": 1}], "sections": [], "tables": []})
    units, _ = method(me, markdown, RECIPE, broken)
    assert [u.heading for u in units] == ["A"]


def test_a_paragraph_over_a_page_break_changes_page_where_the_parser_cut_it():
    d = DoclingDocument(name="long")
    d.add_page(page_no=1, size=Size(width=600, height=800))
    d.add_page(page_no=2, size=Size(width=600, height=800))
    d.add_heading("Contract", level=1, prov=_prov(1, 10))
    first, second = "alpha beta gamma delta ", "epsilon zeta eta theta"
    both = [
        ProvenanceItem(page_no=1, bbox=_prov(1, 40).bbox, charspan=(0, len(first))),
        ProvenanceItem(page_no=2, bbox=_prov(2, 10).bbox, charspan=(len(first), len(first + second))),
    ]
    d.add_text(DocItemLabel.TEXT, first + second, prov=both[0])
    d.texts[-1].prov.append(both[1])
    [section] = native_sections(extract_docling(d, native=True))
    assert section.raw.count("<!--PAGE:2-->") == 1
    assert "delta <!--PAGE:2-->epsilon" in section.raw
    _, chunks = chunk_document("", RECIPE, native=[section])
    assert (chunks[0].page_start, chunks[0].page_end) == (1, 2)
    assert "epsilon zeta" in chunks[0].text and "PAGE" not in chunks[0].text
