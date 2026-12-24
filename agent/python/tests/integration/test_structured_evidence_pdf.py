"""Structured evidence from a real PDF: a table running over several pages with
its headings printed once, and a clause running over a page break. Parsed by the
real Docling PDF pipeline (slow: it loads the layout and table models).

The PDF is generated with LibreOffice, so every value is known; the test skips
without it. Embeddings are faked: nothing here depends on a language model.
"""

from __future__ import annotations

import shutil
import subprocess

import docx
import pytest
from docx.shared import Pt
from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.core.db.models import Chunk, EvidenceVersion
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
from docket.documents.structure.reader import StructureReader

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice is needed to make the PDF"),
]

HEADER = ["Part number", "Description", "Stock", "Unit cost (GBP)", "Bin"]
ITEMS = ["valve", "bracket", "seal", "flange", "rotor", "gasket", "spindle", "bushing"]
ROWS = [
    [f"PN-{1000 + i}", f"{ITEMS[i % 8].title()} type {i}", str(3 + (i * 7) % 90),
     f"{5 + (i * 37) % 800}.{i % 90:02d}", f"B{1 + i % 12}-{1 + i % 8}"]
    for i in range(1, 121)
]
CLAUSE = [f"condition{i} must be satisfied before delivery." for i in range(1, 161)]


def _make_pdf(folder, work):
    document = docx.Document()
    style = document.styles["Normal"]
    style.font.name, style.font.size = "DejaVu Sans", Pt(10)
    document.add_heading("ARTICLE 1. SUPPLY", level=1)
    document.add_paragraph("1.1 Delivery Conditions . " + " ".join(CLAUSE))
    document.add_paragraph("1.2 Risk . Risk passes on delivery.")
    document.add_heading("ARTICLE 2. PARTS REGISTER", level=1)
    table = document.add_table(rows=len(ROWS) + 1, cols=len(HEADER))
    table.style = "Light Grid Accent 1"
    for r, values in enumerate([HEADER, *ROWS]):
        for c, value in enumerate(values):
            table.cell(r, c).text = value
    source = work / "register.docx"
    document.save(str(source))
    subprocess.run(
        ["soffice", f"-env:UserInstallation={(work / 'profile').as_uri()}", "--headless",
         "--convert-to", "pdf", "--outdir", str(folder), str(source)],
        check=True, capture_output=True, timeout=180,
    )


def test_multi_page_table_and_clause_from_a_pdf(migrated_sqlite_engine, tmp_path):
    folder, work = tmp_path / "docs", tmp_path / "work"
    folder.mkdir()
    work.mkdir()
    _make_pdf(folder, work)

    settings = Settings(structured_evidence=True)
    sessions = get_session_factory(migrated_sqlite_engine)
    store_root = tmp_path / "evidence_store"
    for name in ("objects", "manifests", "quarantine", "trash"):
        (store_root / name).mkdir(parents=True)
    store = ContentAddressedStore(store_root)
    parser = DoclingParser(generate_page_images=False, capture_structure=True)
    pipeline = IngestionPipeline(
        session_factory=sessions, evidence_manager=EvidenceManager(store, sessions), parser=parser,
        index_manager=IndexManager(FtsIndexWriter(migrated_sqlite_engine),
                                   LanceIndexWriter(tmp_path / "lancedb"), FakeInferenceGateway()),
        chunk_recipe=docling_recipe(settings, parser.parser_name, parser.parser_version), settings=settings,
    )
    source = SourceManager(sessions).register_source(folder)
    result = pipeline.run_ingestion_for_source(source.id)
    assert result.files_failed == 0, [f.error for f in result.file_results]
    with sessions() as session:
        version = session.execute(select(EvidenceVersion.id)).scalar_one()
        chunks = dict(session.execute(select(Chunk.id, Chunk.text)).all())
    reader = StructureReader(sessions, store)
    record = reader.record(version, [version])

    # One logical table over several pages, headings carried to each.
    [table] = record["tables"]
    pages = [p["locators"][0]["page"] for p in table["parts"]]
    assert len(pages) >= 3 and pages == list(range(pages[0], pages[0] + len(pages)))
    assert [p["header"] for p in table["parts"]] == ["printed"] + ["carried"] * (len(pages) - 1)
    assert all(p["layout"] == "repaired" and p["parser_cells"] for p in table["parts"][1:])
    assert [c["name"] for c in table["columns"]] == HEADER
    held = [[c.get("joined_value", c["value"]) for c in row["cells"]] for row in table["rows"]]
    assert held == ROWS  # every row, in order, exactly as written
    assert all(row["coverage"] == 1.0 for row in table["rows"])
    for row in table["rows"]:
        text = " ".join(chunks[i] for i in row["passages"])
        assert all(value in text for value in (c["value"] for c in row["cells"]))

    # A row cut by a page break is rejoined, and keeps its two extracted parts.
    split = [(i, row) for i, row in enumerate(table["rows"]) if row.get("continued")]
    assert split
    for index, row in split:
        [cell] = [c for c in row["cells"] if "continuation" in c]
        assert cell["value"] != cell["joined_value"] == ROWS[index][1]
        assert f"{cell['value']} {cell['continuation'][0]['value']}" == ROWS[index][1]
        [found] = reader.rows([version], where={"Part number": ROWS[index][0], "Description": ROWS[index][1]})
        assert found.split_across_pages and len(found.pages) == 2 and found.complete
        cited = [" ".join(e.text.split()) for e in found.evidence]
        assert any(cell["value"] in text for text in cited)
        assert any(f"| {cell['continuation'][0]['value']} |" in text for text in cited)

    # A row on the last page comes with headings, its page and current citations.
    last = ROWS[-1]
    [found] = reader.rows([version], where={"Part number": last[0]})
    assert [found.values[name] for name in HEADER] == last
    assert found.pages == [pages[-1]] and found.complete
    cited = " ".join(e.text for e in found.evidence)
    assert all(value in cited for value in [*HEADER, *last])
    assert {e.chunk_id for e in found.evidence} <= set(chunks)
    assert all(c["locator"]["bbox"] for c in found.cells)

    # The clause crosses a page break and several passages.
    [clause] = reader.sections([version], number="1.1")
    assert len(clause.pages) >= 2 and len(clause.evidence) >= 2 and clause.complete
    assert CLAUSE[0] in clause.text and CLAUSE[-1] in clause.text and "Risk passes" not in clause.text
    assert clause.path == ["1 SUPPLY", "1.1 Delivery Conditions"]
    cited = " ".join(" ".join(e.text.split()) for e in clause.evidence)
    assert all(sentence in cited for sentence in CLAUSE)
