"""Shared fixtures/helpers for the ingestion-pipeline tests (mirrors
`tests/unit/eval/conftest.py`'s precedent for this package's tests): real
Docling parsing (via small generated `.docx` fixture files, same technique
as `test_docling_wrapper.py`'s real-file smoke test), `FakeInferenceGateway`
for embeddings (no Ollama dependency, so this stays a fast-ish unit test
despite exercising real Docling), and a real migrated SQLite DB + real
LanceDB dir (both under `tmp_path`).
"""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import docx
import openpyxl
import pytest
from pptx import Presentation
from pptx.chart.data import CategoryChartData
from pptx.enum.chart import XL_CHART_TYPE
from pptx.util import Inches
from sqlalchemy import Engine, select

from docket.core.db.engine import get_session_factory
from docket.core.db.models import (
    Chunk,
    EvidenceVersion,
    IngestionJob,
    IngestionJobStatus,
    VersionStatus,
)
from docket.knowledge.evidence.manager import EvidenceManager
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.index.fts_index import FtsIndexWriter
from docket.knowledge.index.manager import IndexManager
from docket.knowledge.index.vector_index import LanceIndexWriter
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.documents.parsing.legacy_office import LegacyConverter
from docket.documents.ingestion.pipeline import IngestionPipeline
from docket.documents.parsing.docling_wrapper import DoclingParser
from docket.documents.parsing.recipes import DEFAULT_SPLITTER, ChunkRecipe
from docket.knowledge.sources.manager import SourceManager


def _write_docx(path: Path, heading: str, body: str) -> None:
    document = docx.Document()
    document.add_heading(heading, level=1)
    document.add_paragraph(body)
    document.save(str(path))


def _write_xlsx(path: Path, sheet_name: str, headers: list[str], rows: list[list]) -> None:
    """Write a minimal real `.xlsx` fixture: one sheet named `sheet_name`
    with a header row followed by `rows` of data -- the xlsx-ingestion
    counterpart to `_write_docx` above."""
    workbook = openpyxl.Workbook()
    worksheet = workbook.active
    worksheet.title = sheet_name
    worksheet.append(headers)
    for row in rows:
        worksheet.append(row)
    workbook.save(str(path))


def _write_pptx(
    path: Path,
    *,
    slide_text: str | None = "Slide title text",
    table_headers: list[str] | None = None,
    table_rows: list[list] | None = None,
    chart_categories: list[str] | None = None,
    chart_series: dict[str, list[float]] | None = None,
    notes_text: str | None = None,
) -> None:
    """Write a minimal real `.pptx` fixture with one slide carrying whatever
    combination of visible text / a table / a chart / speaker notes the
    caller asks for -- the pptx-ingestion counterpart to `_write_xlsx`
    above. Passing `None` for a given piece omits it from the slide
    entirely (e.g. a slide with only a table and no free text)."""
    presentation = Presentation()
    slide = presentation.slides.add_slide(presentation.slide_layouts[6])  # blank layout

    if slide_text is not None:
        textbox = slide.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(4), Inches(1))
        textbox.text_frame.text = slide_text

    if table_headers is not None and table_rows is not None:
        n_rows = 1 + len(table_rows)
        n_cols = len(table_headers)
        table_shape = slide.shapes.add_table(
            n_rows, n_cols, Inches(0.5), Inches(2), Inches(4), Inches(2)
        )
        table = table_shape.table
        for col, header in enumerate(table_headers):
            table.cell(0, col).text = str(header)
        for row_idx, row_values in enumerate(table_rows, start=1):
            for col, value in enumerate(row_values):
                table.cell(row_idx, col).text = str(value)

    if chart_categories is not None and chart_series is not None:
        chart_data = CategoryChartData()
        chart_data.categories = chart_categories
        for series_name, values in chart_series.items():
            chart_data.add_series(series_name, values)
        slide.shapes.add_chart(
            XL_CHART_TYPE.COLUMN_CLUSTERED,
            Inches(5),
            Inches(0.5),
            Inches(4),
            Inches(3),
            chart_data,
        )

    if notes_text is not None:
        slide.notes_slide.notes_text_frame.text = notes_text

    presentation.save(str(path))


@pytest.fixture(scope="module")
def parser() -> DoclingParser:
    # Constructed once per test module: Docling loads its models on
    # DocumentConverter() construction (expensive the first time).
    return DoclingParser()


@pytest.fixture()
def env(
    migrated_sqlite_engine: Engine, tmp_path: Path, parser: DoclingParser
) -> SimpleNamespace:
    session_factory = get_session_factory(migrated_sqlite_engine)

    store_root = tmp_path / "evidence_store"
    for sub in ("objects", "manifests", "quarantine", "trash"):
        (store_root / sub).mkdir(parents=True, exist_ok=True)
    store = ContentAddressedStore(store_root)
    evidence_manager = EvidenceManager(store, session_factory)

    gateway = FakeInferenceGateway()
    fts = FtsIndexWriter(migrated_sqlite_engine)
    vector = LanceIndexWriter(tmp_path / "lancedb")
    index_manager = IndexManager(fts, vector, gateway)

    chunk_recipe = ChunkRecipe(
        chunk_size=200,
        overlap=40,
        splitter=DEFAULT_SPLITTER,
        parser_name=parser.parser_name,
        parser_version=parser.parser_version,
    )

    pipeline = IngestionPipeline(
        session_factory=session_factory,
        evidence_manager=evidence_manager,
        parser=parser,
        index_manager=index_manager,
        chunk_recipe=chunk_recipe,
        # Never depend on (or launch) a real LibreOffice in the default fixture.
        legacy_converter=LegacyConverter(enabled=False),
    )

    source_manager = SourceManager(session_factory)
    folder = tmp_path / "docs"
    folder.mkdir()
    source = source_manager.register_source(folder)

    return SimpleNamespace(
        session_factory=session_factory,
        gateway=gateway,
        fts=fts,
        vector=vector,
        pipeline=pipeline,
        source_manager=source_manager,
        source=source,
        folder=folder,
    )


def _chunk_ids_for_file(env: SimpleNamespace, file_path: Path) -> set[str]:
    """Chunk ids belonging to `file_path`'s *current* (latest lineage slot,
    i.e. `status != SUPERSEDED`) EvidenceVersion only -- a file's earlier
    (superseded) version keeps its own old Chunk rows around in SQLite for
    audit purposes even after reconciliation removes them from the indexes,
    so this must not match those too."""
    with env.session_factory() as session:
        rows = session.execute(
            select(Chunk.id)
            .join(EvidenceVersion, Chunk.evidence_version_id == EvidenceVersion.id)
            .where(
                EvidenceVersion.file_path == str(file_path),
                EvidenceVersion.status != VersionStatus.SUPERSEDED,
            )
        ).scalars().all()
        return set(rows)


def _job_status(env: SimpleNamespace, job_id: str) -> IngestionJobStatus:
    with env.session_factory() as session:
        job = session.get(IngestionJob, job_id)
        return job.status
