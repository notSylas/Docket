"""The table engine on real PDFs read by the Docling PDF pipeline (slow).

PDFs are generated with LibreOffice, so every value and total is known; the
tests skip without it. Embeddings are faked: no language model is involved.

The parser does not read every layout correctly, which is the point of half of
these tests: whatever it does, no wrong figure may be accepted as verified.
"""

from __future__ import annotations

import copy
import shutil
import subprocess
from decimal import Decimal
from types import SimpleNamespace

import docx
import pytest
from docx.oxml import OxmlElement
from docx.oxml.ns import qn
from docx.shared import Inches, Pt
from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.engine import get_session_factory
from docket.core.db.models import EvidenceVersion
from docket.knowledge.evidence.manager import EvidenceManager
from docket.knowledge.evidence.store import ContentAddressedStore
from docket.knowledge.evidence.structure_store import load_structure, save_structure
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

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(shutil.which("soffice") is None, reason="LibreOffice is needed to make the PDFs"),
]

HEADER = ["Part number", "Description", "Stock", "Unit cost (GBP)", "Bin"]
ITEMS = ["valve", "bracket", "seal", "flange", "rotor", "gasket", "spindle", "bushing"]


def _rows(prefix: str, count: int) -> list[list[str]]:
    return [
        [f"{prefix}-{1000 + i}", f"{ITEMS[i % 8]} {i}", str(3 + (i * 7) % 90),
         f"{5 + (i * 37) % 800}.{i % 90:02d}", f"B{1 + i % 12}-{1 + i % 8}"]
        for i in range(1, count + 1)
    ]


SHORT, DENSE = _rows("SH", 18), _rows("DN", 18)
REPEATED, CARRIED = _rows("RP", 100), _rows("CF", 100)
_WIDTHS = [1.2, 1.8, 0.8, 1.3, 0.8]


def _stock(rows) -> int:
    return sum(int(r[2]) for r in rows)


def _cost(rows) -> Decimal:
    return sum(Decimal(r[3]) for r in rows)


def _pdf(
    folder, work, name: str, rows, *, repeat: bool = False, style_name: str = "Light Grid Accent 1",
    height: int | None = None, second_page: bool = False,
) -> None:
    document = docx.Document()
    style = document.styles["Normal"]
    style.font.name, style.font.size = "DejaVu Sans", Pt(10)
    document.add_heading(name.title(), 1)
    table = document.add_table(rows=len(rows) + 1, cols=len(HEADER))
    table.style = style_name
    for r, values in enumerate([HEADER, *rows]):
        for c, value in enumerate(values):
            table.cell(r, c).text = value
            if height:
                table.cell(r, c).width = Inches(_WIDTHS[c])
    if repeat:
        mark = OxmlElement("w:tblHeader")
        mark.set(qn("w:val"), "true")
        table.rows[0]._tr.get_or_add_trPr().append(mark)
    for row in table.rows:  # no row is split over a page break
        keep = OxmlElement("w:cantSplit")
        keep.set(qn("w:val"), "true")
        row._tr.get_or_add_trPr().append(keep)
        if height:
            row.height = Pt(height)
    if second_page:
        document.add_page_break()
        document.add_paragraph("Appendix. Nothing further is listed.")
    source = work / f"{name}.docx"
    document.save(str(source))
    subprocess.run(
        ["soffice", f"-env:UserInstallation={(work / 'profile').as_uri()}", "--headless",
         "--convert-to", "pdf", "--outdir", str(folder), str(source)],
        check=True, capture_output=True, timeout=180,
    )


def _scanned(source, target) -> None:
    """A picture of each page of ``source``: no text layer."""
    import pypdfium2 as pdfium

    pages = [page.render(scale=3).to_pil().convert("RGB") for page in pdfium.PdfDocument(str(source))]
    pages[0].save(target, save_all=True, append_images=pages[1:], resolution=216)


@pytest.fixture(scope="module")
def library(tmp_path_factory):
    from alembic import command

    from conftest import _alembic_config
    from docket.core.db.engine import get_engine

    root = tmp_path_factory.mktemp("tables")
    folder, work = root / "docs", root / "work"
    folder.mkdir()
    work.mkdir()
    _pdf(folder, work, "short", SHORT, style_name="Table Grid", height=18, second_page=True)
    _pdf(folder, work, "dense", DENSE)  # a layout the parser garbles
    _pdf(folder, work, "repeated", REPEATED, repeat=True)
    _pdf(folder, work, "carried", CARRIED, height=18)
    _scanned(folder / "short.pdf", folder / "scanned.pdf")

    command.upgrade(_alembic_config(root / "docket.sqlite3"), "head")
    engine = get_engine(root / "docket.sqlite3")
    sessions = get_session_factory(engine)
    for name in ("objects", "manifests", "quarantine", "trash"):
        (root / "evidence_store" / name).mkdir(parents=True)
    store = ContentAddressedStore(root / "evidence_store")
    settings = Settings(structured_evidence=True)
    parser = DoclingParser(generate_page_images=False, capture_structure=True)
    pipeline = IngestionPipeline(
        session_factory=sessions, evidence_manager=EvidenceManager(store, sessions), parser=parser,
        index_manager=IndexManager(FtsIndexWriter(engine), LanceIndexWriter(root / "lancedb"),
                                   FakeInferenceGateway()),
        chunk_recipe=docling_recipe(settings, parser.parser_name, parser.parser_version), settings=settings,
    )
    source = SourceManager(sessions).register_source(folder)
    result = pipeline.run_ingestion_for_source(source.id)
    assert result.files_failed == 0, [f.error for f in result.file_results]
    with sessions() as session:
        versions = {
            v.file_path.rsplit("/", 1)[-1].removesuffix(".pdf"): v.id
            for v in session.execute(select(EvidenceVersion)).scalars()
        }
    yield SimpleNamespace(engine=TableEngine(sessions, store), store=store, versions=versions)
    engine.dispose()


def _table(library, name: str) -> dict:
    record = library.engine.records(library.versions.values())[library.versions[name]]
    return record["tables"][0]


def _run(library, name: str, **plan):
    return library.engine.execute({"table": _table(library, name)["id"], **plan}, [library.versions[name]])


def _refused(library, name: str, **plan) -> Refusal:
    with pytest.raises(Refusal) as caught:
        _run(library, name, **plan)
    return caught.value


def _lookup(part: str) -> dict:
    return dict(operation="lookup", filters=[{"column": "Part number", "value": part}],
                columns=["Stock", "Unit cost (GBP)"])


def test_a_cleanly_read_table_is_computed_exactly_and_cited(library):
    total = _run(library, "short", operation="sum", column="Unit cost (GBP)")
    assert (Decimal(total.value), total.unit, total.verification) == (_cost(SHORT), "GBP", "verified")
    assert [o.original for o in total.operands] == [r[3] for r in SHORT]
    assert int(_run(library, "short", operation="sum", column="Stock").value) == _stock(SHORT)
    assert _run(library, "short", operation="count").value == str(len(SHORT))
    top = _run(library, "short", operation="max", column="Stock")
    assert int(top.value) == max(int(r[2]) for r in SHORT)
    last = _run(library, "short", **_lookup(SHORT[-1][0]))
    assert [o.original for o in last.operands] == SHORT[-1][2:4] and last.verification == "verified"
    cited = " ".join(e.text for e in last.evidence)
    assert all(value in cited for value in (*SHORT[-1][2:4], "Stock", "Part number"))
    assert last.operands[0].locator["page"] == 1 and last.operands[0].locator["bbox"]


@pytest.mark.parametrize(("name", "rows"), [
    ("short", SHORT), ("dense", DENSE), ("repeated", REPEATED), ("carried", CARRIED), ("scanned", SHORT),
])
def test_no_layout_yields_a_wrong_verified_figure(library, name, rows):
    """Over every table the parser produced, whatever shape it came out in."""
    version = library.versions[name]
    expected = {"Stock": str(_stock(rows)), "Unit cost (GBP)": str(_cost(rows))}
    for table in library.engine.records([version])[version]["tables"]:
        plans = [{"operation": "sum", "column": column} for column in expected] + [{"operation": "count"}]
        plans += [_lookup(r[0]) for r in rows]
        for plan in plans:
            try:
                result = library.engine.execute({"table": table["id"], **plan}, [version])
            except Refusal:
                continue
            if result.verification != "verified":
                assert plan["operation"] == "lookup"  # totals are never merely inferred
            elif plan["operation"] == "count":
                assert result.value == str(len(rows))
            elif plan["operation"] == "sum":
                assert Decimal(result.value) == Decimal(expected[plan["column"]])
            else:
                [row] = [r for r in rows if r[0] == plan["filters"][0]["value"]]
                assert [o.original for o in result.operands] == row[2:4]


@pytest.mark.parametrize("name", ["dense", "repeated", "carried", "scanned"])
def test_doubtful_tables_are_not_totalled(library, name):
    version = library.versions[name]
    for table in library.engine.records([version])[version]["tables"]:
        with pytest.raises(Refusal) as caught:
            library.engine.execute({"table": table["id"], "operation": "count"}, [version])
        assert caught.value.code in ("unverified_data", "incomplete_data")


def test_a_row_under_carried_headings_is_answered_as_inferred(library):
    assert [p["header"] for p in _table(library, "carried")["parts"]][1] == "carried"
    first = _run(library, "carried", **_lookup(CARRIED[0][0]))
    assert first.verification == "verified"  # printed on the page with its headings
    later = _run(library, "carried", **_lookup(CARRIED[-1][0]))
    assert later.verification == "inferred" and [o.original for o in later.operands] == CARRIED[-1][2:4]
    assert any("carried over" in note for note in later.notes)


def test_a_scanned_row_is_never_verified(library):
    found = _run(library, "scanned", **_lookup(SHORT[2][0]))
    assert found.verification == "unchecked" and found.notes


def _with_tampered_record(library, name: str, change):
    version = library.versions[name]
    original = load_structure(library.store, version, 1)
    altered = copy.deepcopy(original)
    change(altered["tables"][0])
    save_structure(library.store, altered)
    return original


def test_a_value_the_page_does_not_show_is_not_trusted(library):
    def change(table):
        table["rows"][4]["cells"][2]["value"] = "999"
        table["rows"][4]["cells"][2]["derived"] = {"type": "number", "number": "999"}

    original = _with_tampered_record(library, "short", change)
    try:
        refusal = _refused(library, "short", operation="sum", column="Stock")
        assert refusal.code == "unverified_data" and "does not match the page" in refusal.message
        assert _run(library, "short", **_lookup(SHORT[4][0])).verification == "unchecked"
    finally:
        save_structure(library.store, original)


def test_a_row_the_parser_missed_is_noticed(library):
    original = _with_tampered_record(library, "short", lambda table: table["rows"].pop(7))
    try:
        refusal = _refused(library, "short", operation="sum", column="Stock")
        assert refusal.code == "incomplete_data" and "not read" in refusal.message
    finally:
        save_structure(library.store, original)
    assert int(_run(library, "short", operation="sum", column="Stock").value) == _stock(SHORT)


def test_a_page_cap_blocks_totals(library):
    capped = TableEngine(library.engine._session_factory, library.store, max_pages=1)
    version = library.versions["short"]
    with pytest.raises(Refusal) as caught:
        capped.execute({"table": _table(library, "short")["id"], "operation": "count"}, [version])
    assert caught.value.code == "incomplete_data"
