"""Native document chunking over files converted by the real Docling (a Word file, and the same report as a PDF when
LibreOffice is there): the structure the Markdown path flattens is kept, citations stay linked, the table engine
returns the same exact figures with the flag off and on, and evidence scope still bounds what is read. No model:
embeddings are the deterministic fake."""

from __future__ import annotations

import json
import shutil
import subprocess
from decimal import Decimal
from pathlib import Path

import docx
import pytest
from docx.shared import Pt
from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.core.db.models import Chunk, EvidenceUnit, EvidenceVersion
from docket.knowledge.evidence.manager import EvidenceManager
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.manager import IndexManager
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.documents.parsing.docling_wrapper import DoclingParser
from docket.documents.parsing.recipes import docling_recipe
from docket.knowledge.retrieval.authorization import evidence_scope
from docket.knowledge.retrieval.hybrid import fts_search
from docket.documents.ingestion.pipeline import IngestionPipeline
from docket.knowledge.sources.manager import SourceManager
from docket.documents.structure.reader import StructureReader
from docket.intelligence.tables.engine import TableEngine

# Kept out of tests/integration (whose tests are skipped without Ollama): nothing here calls a model.
# It loads the Docling layout models from the local cache, so it takes about a minute.

REGIONS = {"Northern": [412, 438, 471], "Southern": [389, 401, 427], "Eastern": [256, 270, 281]}


def _report(path, company):
    d = docx.Document()
    d.styles["Normal"].font.name, d.styles["Normal"].font.size = "DejaVu Sans", Pt(10)
    d.add_heading(f"{company} Annual Report", level=1)
    d.add_heading("1. Results", level=2)
    d.add_heading("1.1 Revenue", level=3)
    d.add_paragraph("Table 1: Revenue by region")
    t = d.add_table(rows=1 + len(REGIONS), cols=4)
    t.style = "Table Grid"
    for c, v in enumerate(["Region", "Q1", "Q2", "Q3"]):
        t.cell(0, c).text = v
    for r, (name, vals) in enumerate(REGIONS.items(), start=1):
        for c, v in enumerate([name, *map(str, vals)]):
            t.cell(r, c).text = v
    d.add_heading("1.2 Staffing", level=3)
    d.add_paragraph("The Eastern region employed 48 people.")
    d.save(str(path))


def _library(tmp_path, name, files, native):
    from alembic import command

    from alembic.config import Config

    here = Path(__file__).resolve().parents[2]

    def _alembic_config(sqlite_path):
        config = Config(str(here / "alembic.ini"))
        config.set_main_option("script_location", str(here / "src" / "docket" / "core" / "db" / "migrations"))
        config.set_main_option("sqlalchemy.url", f"sqlite:///{sqlite_path}")
        return config

    from docket.core.db.engine import get_engine

    root = tmp_path / name
    docs = root / "docs"
    docs.mkdir(parents=True)
    for f in files:
        shutil.copy(f, docs / f.name)
    command.upgrade(_alembic_config(root / "docket.sqlite3"), "head")
    engine = get_engine(root / "docket.sqlite3")
    sessions = get_session_factory(engine)
    for d in ("objects", "manifests", "quarantine", "trash"):
        (root / "evidence_store" / d).mkdir(parents=True)
    store = ContentAddressedStore(root / "evidence_store")
    settings = Settings(structured_evidence=True, native_document_chunking=native)
    parser = DoclingParser(generate_page_images=False, capture_structure=True, native_structure=native)
    pipeline = IngestionPipeline(
        session_factory=sessions, evidence_manager=EvidenceManager(store, sessions), parser=parser,
        index_manager=IndexManager(FtsIndexWriter(engine), LanceIndexWriter(root / "lancedb"), FakeInferenceGateway()),
        chunk_recipe=docling_recipe(settings, parser.parser_name, parser.parser_version), settings=settings)
    result = pipeline.run_ingestion_for_source(SourceManager(sessions).register_source(docs).id)
    assert result.files_failed == 0, [f.error for f in result.file_results]
    with sessions() as s:
        versions = {v.file_path.rsplit("/", 1)[-1]: v.id for v in s.execute(select(EvidenceVersion)).scalars()}
    return engine, sessions, store, versions


@pytest.fixture(scope="module")
def files(tmp_path_factory):
    root = tmp_path_factory.mktemp("native")
    out = []
    for i, company in enumerate(["Northwind", "Harbor"]):
        path = root / f"report_{i}.docx"
        _report(path, company)
        out.append(path)
    return out


def test_word_hierarchy_tables_and_figures_with_the_flag_off_and_on(files, tmp_path):
    off = _library(tmp_path, "off", files, native=False)
    on = _library(tmp_path, "on", files, native=True)

    def units(lib):
        with lib[1]() as s:
            return [(lib[3] and next(n for n, v in lib[3].items() if v == u.evidence_version_id), u.heading,
                     json.loads(u.locator_json or "{}")) for u in s.execute(select(EvidenceUnit)).scalars()]

    off_units, on_units = units(off), units(on)
    # Markdown: the level-3 sections are not boundaries; native: every heading is, with its full path
    assert "1.1 Revenue" not in [h for _, h, _ in off_units]
    paths = {h: loc.get("heading_path") for n, h, loc in on_units if n == "report_0.docx"}
    assert paths["1.1 Revenue"] == ["Northwind Annual Report", "1. Results", "1.1 Revenue"]
    assert paths["1.2 Staffing"] == ["Northwind Annual Report", "1. Results", "1.2 Staffing"]

    # the stored structure and the engine's figures are the same whichever way the text was cut
    for name in ("report_0.docx", "report_1.docx"):
        figures = []
        for engine, sessions, store, versions in (off, on):
            vid = versions[name]
            record = TableEngine(sessions, store).records([vid])[vid]
            [table] = record["tables"]
            col = next(c["name"] for c in table["columns"] if c["name"].endswith("Q3"))
            result = TableEngine(sessions, store).execute({"table": table["id"], "operation": "sum", "column": col}, [vid])
            figures.append((Decimal(result.value), result.verification, [o.original for o in result.operands]))
            assert all(row["coverage"] == 1.0 for row in table["rows"])  # citations still found in the chunks
        assert figures[0] == figures[1] == (Decimal(sum(v[2] for v in REGIONS.values())), "verified", ["471", "427", "281"])

    # evidence scope still bounds retrieval over native chunks
    engine, sessions, store, versions = on
    own, other = versions["report_0.docx"], versions["report_1.docx"]
    with sessions() as s:
        chunk_versions = dict(s.execute(select(Chunk.id, Chunk.evidence_version_id)).all())
    with evidence_scope([own]):
        found = fts_search(engine, "Northern 471", 10)
    assert found and {chunk_versions[c] for c in found} == {own}
    with evidence_scope([]):
        assert fts_search(engine, "Northern 471", 10) == []
    reader = StructureReader(sessions, store)
    assert reader.record(other, [own]) is None  # a record outside the allowed versions is not read
    assert reader.record(own, [own]) is not None


@pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice is needed to make the PDF")
def test_pdf_pages_and_boxes_are_kept_on_the_unit(files, tmp_path):
    work = tmp_path / "pdf"
    work.mkdir()
    subprocess.run(["soffice", f"-env:UserInstallation={(work / 'profile').as_uri()}", "--headless", "--convert-to",
                    "pdf", "--outdir", str(work), str(files[0])], check=True, capture_output=True, timeout=180)
    engine, sessions, store, versions = _library(tmp_path, "pdf", [work / "report_0.pdf"], native=True)
    with sessions() as s:
        units = [json.loads(u.locator_json or "{}") for u in s.execute(select(EvidenceUnit)).scalars()]
        pages = [c.page_start for c in s.execute(select(Chunk)).scalars()]
    assert all(pages) and all(u.get("regions") for u in units)
    assert any(r["kind"] == "table" and r["bbox"] for u in units for r in u["regions"])
    assert all(u["heading_path"][0] == "Northwind Annual Report" for u in units if u.get("heading_path"))
