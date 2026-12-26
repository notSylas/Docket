"""Structured evidence end to end: real Docling (.docx), openpyxl and CSV
parsing through `IngestionPipeline`, then retrieval of whole clauses and table
rows, with the existing chunks and citations unchanged."""

from __future__ import annotations

import csv
import datetime
import pickle
from pathlib import Path
from types import SimpleNamespace

import docx
import openpyxl
import pytest
from sqlalchemy import select, text

from conftest import _write_docx
from docket.core.config import Settings
from docket.core.db.models import Chunk, EvidenceUnit, EvidenceVersion, VersionStatus
from docket.knowledge.evidence.structure_store import load_structure, save_structure, structure_path
from docket.documents.parsing.recipes import recipe_family
from docket.knowledge.retrieval.resolver import EvidenceResolver
from docket.knowledge.sources.purge import SourcePurgeService
from docket.documents.structure import build
from docket.documents.structure.passages import load_chunks, stored_passages
from docket.documents.structure.reader import StructureReader

OPENING = "2.5 Non-Compete Covenant . During the Term Distributor shall not sell any Competing Product"
MIDDLE_END = "and this restriction survives for twelve months after termination."
CONTINUATION = "Notwithstanding the foregoing, the restriction does not apply to products listed in Schedule Q."


def _filler(tag: str, count: int) -> str:
    return " ".join(f"{tag}{i} obligation applies" for i in range(count))


def _contract(path) -> None:
    d = docx.Document()
    d.add_heading("ARTICLE 1. DEFINITIONS", level=1)
    d.add_paragraph("1.1 ' Affiliate ' means any entity controlling a Party. " + _filler("def", 40))
    d.add_heading("ARTICLE 2. GRANT OF RIGHTS", level=1)
    d.add_paragraph("2.4 Reservation . All other rights are reserved. " + _filler("res", 40))
    d.add_paragraph(f"{OPENING} anywhere, " + _filler("compete", 120) + " " + MIDDLE_END)
    d.add_paragraph("(a) Exceptions . The following are permitted:")
    d.add_paragraph("(i) samples supplied for regulatory review;")
    d.add_paragraph("(ii) passive investments below five percent.")
    d.add_paragraph(CONTINUATION + " " + _filler("tail", 30))
    d.add_paragraph("2.6 No Activities Outside the Territory . Distributor shall not export. " + _filler("exp", 20))
    d.add_heading("ARTICLE 3. GOVERNANCE", level=1)
    d.add_paragraph("3.1 Committee . The Parties shall establish a committee.")
    d.save(str(path))


CSV_ROWS = [
    ["Invoice", "Customer", "Amount", "Due date", "Code", "Note"],
    ["INV-001", "Aldwick Ltd", "1,250.50", "2026-03-04", "007", 'said "hold", then paid'],
    ["INV-002", "Brenmoor Co", "(300)", "2026-04-01", "012", ""],
    ["INV-003", "Corvale plc", "£75", "03/04/2026", "100", "  spaced  "],
]


def _csv(path) -> None:
    with open(path, "w", newline="", encoding="utf-8") as stream:
        csv.writer(stream).writerows(CSV_ROWS)


def _workbook(path) -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Sales"
    sheet.append(["Region", "Q1", "Q2", "Share", "Closed"])
    sheet.append(["North", 1200, 1350.5, 0.25, datetime.date(2026, 3, 31)])
    sheet.append(["South", 0, None, 0.75, None])
    sheet.append(["Total", "=SUM(B2:B3)", None, None, None])
    sheet["D2"].number_format = sheet["D3"].number_format = "0%"
    sheet.row_dimensions[3].hidden = True
    stock = book.create_sheet("Stock")
    stock.append(["Region", "Units"])
    stock.append(["North", 7])
    book.create_sheet("Empty")
    book.save(str(path))


@pytest.fixture()
def structured(env: SimpleNamespace, monkeypatch) -> SimpleNamespace:
    """`env` with structured capture switched on."""
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    monkeypatch.setattr(env.pipeline._parser, "_capture_structure", True)
    env.store = env.pipeline._evidence_manager.store
    env.reader = StructureReader(env.session_factory, env.store)
    return env


def _ingest(env) -> dict[str, str]:
    result = env.pipeline.run_ingestion_for_source(env.source.id)
    assert result.files_failed == 0, [f.error for f in result.file_results]
    with env.session_factory() as session:
        rows = session.execute(
            select(EvidenceVersion).where(EvidenceVersion.status == VersionStatus.READY)
        ).scalars()
        return {v.file_path.rsplit("/", 1)[-1]: v.id for v in rows}


def _database(env) -> dict[str, list]:
    with env.session_factory() as session:
        names = [r[0] for r in session.execute(text(
            "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'fts_chunks%' ORDER BY name"))]
        return {n: sorted(map(repr, session.execute(text(f'SELECT * FROM "{n}"')).all())) for n in names}


# -- clauses ------------------------------------------------------------------------


def test_a_clause_split_across_passages_is_returned_whole(structured):
    _contract(structured.folder / "agreement.docx")
    versions = _ingest(structured)
    scope = versions.values()

    [clause] = structured.reader.sections(scope, number="2.5")

    assert clause.title == "Non-Compete Covenant" and clause.basis == "numbering"
    assert clause.path == ["2 GRANT OF RIGHTS", "2.5 Non-Compete Covenant"]
    assert clause.text.startswith(OPENING) and MIDDLE_END in clause.text and CONTINUATION in clause.text
    assert "(ii) passive investments below five percent." in clause.text
    assert "No Activities Outside" not in clause.text and "Reservation" not in clause.text
    assert clause.complete and len(clause.evidence) >= 2
    # The opening and the continuation are in different passages: one passage
    # alone, which is all a search hit gives, would lose part of the clause.
    assert not any(OPENING[:40] in e.text and CONTINUATION[:40] in e.text for e in clause.evidence)
    cited = " ".join(" ".join(e.text.split()) for e in clause.evidence)
    for fragment in (OPENING, MIDDLE_END, CONTINUATION):
        assert fragment in cited
    assert all(e.citation_label.startswith("[agreement.docx #chk_") for e in clause.evidence)


def test_section_hierarchy_and_paragraph_boundaries_survive(structured):
    _contract(structured.folder / "agreement.docx")
    version = _ingest(structured)["agreement.docx"]
    record = structured.reader.record(version, [version])

    sections = {s["number"]: s for s in record["sections"] if s["number"]}
    by_id = {s["id"]: s for s in record["sections"]}
    parent = {n: by_id[s["parent_id"]]["number"] for n, s in sections.items() if s["parent_id"]}
    assert parent == {"1.1": "1", "2.4": "2", "2.5": "2", "(a)": "2.5", "(i)": "(a)", "(ii)": "(a)",
                      "2.6": "2", "3.1": "3"}
    assert sections["2.5"]["child_ids"] == [sections["(a)"]["id"]]
    paragraphs = [b["text"] for b in record["blocks"] if b["section_id"] == sections["2.5"]["id"]]
    assert len(paragraphs) == 1 and paragraphs[0].startswith(OPENING)
    assert all(b["coverage"] == 1.0 for b in record["blocks"])
    assert [s.number for s in structured.reader.sections([version], title="grant of rights")] == ["2"]


# -- tables ---------------------------------------------------------------------------


def test_csv_values_headers_and_locators_match_the_file(structured):
    _csv(structured.folder / "invoices.csv")
    version = _ingest(structured)["invoices.csv"]
    record = structured.reader.record(version, [version])
    [table] = record["tables"]

    names = [c["name"] for c in table["columns"]]
    assert names == CSV_ROWS[0] and table["header_basis"] == "first_record"
    held = [[c["value"] for c in row["cells"]] for row in table["rows"]]
    assert held == CSV_ROWS[1:]  # every field verbatim, empty and spaced ones too
    assert [r["locator"]["record"] for r in table["rows"]] == [2, 3, 4]

    [row] = structured.reader.rows([version], where={"invoice": "INV-002"})
    assert row.values["Customer"] == "Brenmoor Co" and row.values["Note"] == ""
    assert row.complete
    derived = {c["column"]: c.get("derived") for c in row.cells}
    assert derived["Amount"] == {"type": "number", "number": "-300"}
    assert derived["Due date"] == {"type": "date", "date": "2026-04-01"}
    assert derived["Code"] is None  # a code is not a quantity
    locations = {e.location for e in row.evidence}
    assert "Location: invoices.csv > Record 3" in locations
    assert "Location: invoices.csv > Record 1" in locations  # its heading
    assert all(any(v in e.text for e in row.evidence) for v in ("Amount: (300)", "Customer: Brenmoor Co", "Columns: "))

    # The same number written another way matches; a near one does not.
    assert [r.values["Invoice"] for r in structured.reader.rows([version], where={"Amount": "1250.50"})] == ["INV-001"]
    assert structured.reader.rows([version], where={"Amount": "1250"}) == []
    assert structured.reader.rows([version], where={"Due date": "2026-03-04", "Invoice": "INV-002"}) == []
    assert structured.reader.rows([version], where={"No such column": "x"}) == []
    # An ambiguous date stays as written, with nothing derived from it.
    [third] = structured.reader.rows([version], where={"Due date": "03/04/2026"})
    assert "derived" not in {c["column"]: c for c in third.cells}["Due date"]


def test_xlsx_rows_keep_headings_types_and_cell_locators(structured):
    path = structured.folder / "sales.xlsx"
    _workbook(path)
    version = _ingest(structured)["sales.xlsx"]
    record = structured.reader.record(version, [version])

    assert [t["sheet"] for t in record["tables"]] == ["Sales", "Stock"]
    sales = record["tables"][0]
    assert [(c["letter"], c["name"]) for c in sales["columns"]] == [
        ("A", "Region"), ("B", "Q1"), ("C", "Q2"), ("D", "Share"), ("E", "Closed")]
    original = openpyxl.load_workbook(path)["Sales"]
    for row in sales["rows"]:
        for cell in row["cells"]:
            held = original[cell["locator"]["cell"]]
            if "formula" in cell:
                assert cell["formula"] == held.value
            elif cell["value_type"] == "date":
                assert cell["value"].startswith(held.value.date().isoformat())
            else:
                assert cell["value"] == held.value

    [north] = structured.reader.rows([version], where={"Region": "north"}, sheet="Sales")
    assert north.locator == {"sheet": "Sales", "row": 2, "range": "A2:E2"}
    assert north.values["Q1"] == 1200 and north.values["Q2"] == 1350.5
    share = {c["column"]: c for c in north.cells}["Share"]
    assert share["value"] == 0.25 and share["derived"] == {"type": "number", "number": "25", "percent": True}
    assert [e.location for e in north.evidence] == ["Location: sales.xlsx > Sales, range A2:E2"]
    assert "Region: North" in north.evidence[0].text and north.complete

    assert structured.reader.rows([version], where={"Share": "25%"}, sheet="Sales")[0].row_id == north.row_id

    [south] = structured.reader.rows([version], where={"Q1": "0"})
    assert south.locator["hidden"] is True and "Q2" not in south.values  # missing is not zero
    [total] = structured.reader.rows([version], where={"Region": "Total"})
    formula = {c["column"]: c for c in total.cells}["Q1"]
    assert formula["value_type"] == "error" and formula["formula"] == "=SUM(B2:B3)"
    assert "derived" not in formula  # no cached result: nothing is computed
    assert len(structured.reader.rows([version], where={"Region": "North"})) == 2  # both sheets


# -- compatibility and safety ---------------------------------------------------------


def _write_all(folder) -> None:
    _contract(folder / "agreement.docx")
    _csv(folder / "invoices.csv")
    _workbook(folder / "sales.xlsx")


def _content(env) -> list:
    with env.session_factory() as session:
        rows = session.execute(
            select(Chunk, EvidenceUnit, EvidenceVersion)
            .join(EvidenceUnit, Chunk.evidence_unit_id == EvidenceUnit.id)
            .join(EvidenceVersion, Chunk.evidence_version_id == EvidenceVersion.id)
        ).all()
        return sorted(
            (v.file_path, c.ordinal, c.heading, c.text, c.content_hash, c.page_start, c.chunk_recipe_id,
             u.unit_kind, u.locator_json)
            for c, u, v in rows
        )


def test_capture_changes_no_chunk_and_off_stores_nothing(env, monkeypatch, tmp_path):
    _write_all(env.folder)
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=False))
    versions = _ingest(env)
    store = env.pipeline._evidence_manager.store
    assert not (store.root / "structure").exists()
    off = _content(env)

    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    monkeypatch.setattr(env.pipeline._parser, "_capture_structure", True)
    _ingest(env)  # unchanged files are not re-read or rebuilt on their own
    assert not (store.root / "structure").exists()
    for name, version_id in versions.items():
        with env.session_factory() as session:
            path = session.get(EvidenceVersion, version_id).file_path
        family = recipe_family(path)
        parsed = env.pipeline._parse_for_family(family, env.source.id, Path(path))
        env.pipeline._chunk_and_index_version(family, env.source.id, version_id, parsed)
    assert _content(env) == off
    assert len(list((store.root / "structure" / "v1").glob("*.json"))) == 3


def test_explicit_build_leaves_database_and_citations_untouched(env):
    _write_all(env.folder)
    versions = _ingest(env)
    store = env.pipeline._evidence_manager.store
    resolver = EvidenceResolver(env.session_factory)
    with env.session_factory() as session:
        ids = sorted(session.execute(select(Chunk.id)).scalars())
    cited, rows = resolver.resolve_many(ids), _database(env)
    embeds = len(env.gateway.embed_calls)

    env.pipeline._parser._capture_structure = True  # restored by the fixture below

    def rebuild(name: str) -> dict:
        return build.build_for_version(
            env.session_factory, store, versions[name], settings=Settings(),
            document_parser=env.pipeline._parser if name.endswith("docx") else None)

    first = {name: rebuild(name) for name in versions}

    assert _database(env) == rows and resolver.resolve_many(ids) == cited
    assert len(env.gateway.embed_calls) == embeds
    for name, version_id in versions.items():
        record = first[name]
        assert load_structure(store, version_id, 1) == record
        with env.session_factory() as session:
            current = {c.chunk_id for c in load_chunks(session, version_id)}
        assert stored_passages(record) and stored_passages(record) <= current
        assert rebuild(name) == record  # same bytes, same parser: same ids


@pytest.fixture(autouse=True)
def _restore_shared_parser(parser):
    before = parser._capture_structure
    yield
    parser._capture_structure = before


def test_scope_revocation_supersession_and_purge(structured):
    path = structured.folder / "invoices.csv"
    _csv(path)
    old = _ingest(structured)["invoices.csv"]
    where = {"Invoice": "INV-001"}
    assert structured.reader.rows([old], where=where)
    assert structured.reader.rows([], where=where) == []
    assert structured.reader.rows(["ev_other"], where=where) == []
    assert structured.reader.record(old, ["ev_other"]) is None

    path.write_text(path.read_text().replace("Aldwick Ltd", "Dunmere Ltd"))
    new = _ingest(structured)["invoices.csv"]
    assert new != old and structured.reader.rows([old], where=where) == []  # superseded
    assert structured.reader.rows([new], where=where)[0].values["Customer"] == "Dunmere Ltd"

    structured.source_manager.deactivate_source(structured.source.id)
    assert structured.reader.rows([old, new], where=where) == []

    files = [structure_path(structured.store, v, 1) for v in (old, new)]
    assert all(f.exists() for f in files)
    structured.source_manager.request_hard_delete(structured.source.id)
    SourcePurgeService(structured.session_factory, structured.store).purge_source(structured.source.id)
    assert not any(f.exists() for f in files)


def test_rechunked_passages_are_linked_again_and_a_stale_record_is_ignored(structured):
    _contract(structured.folder / "agreement.docx")
    version = _ingest(structured)["agreement.docx"]
    path = structure_path(structured.store, version, 1)
    record = load_structure(structured.store, version, 1)
    for block in record["blocks"]:
        block["passages"] = ["chk_gone"] if block["passages"] else []
    save_structure(structured.store, record)
    [clause] = structured.reader.sections([version], number="2.5")
    assert clause.complete and clause.evidence and "chk_gone" not in {e.chunk_id for e in clause.evidence}

    record["identity"]["content_hash"] = "0" * 64
    save_structure(structured.store, record)
    assert structured.reader.sections([version], number="2.5") == []
    path.write_text("not json")
    assert structured.reader.sections([version], number="2.5") == []


def test_a_structure_failure_never_fails_ingestion(structured, monkeypatch):
    _write_docx(structured.folder / "memo.docx", "Heading", "Body text.")
    _csv(structured.folder / "invoices.csv")

    def broken(*args, **kwargs):
        raise RuntimeError("boom")

    monkeypatch.setattr("docket.documents.parsing.docling_wrapper.extract_docling", broken)
    monkeypatch.setattr("docket.documents.structure.build.save_structure", broken)
    versions = _ingest(structured)
    assert set(versions) == {"memo.docx", "invoices.csv"}
    assert _content(structured)
    parsed = structured.pipeline._parser.parse(structured.source.id, structured.folder / "memo.docx")
    assert parsed.structure is None and "Body text." in parsed.text


def test_captured_document_crosses_the_parse_pool(structured):
    _contract(structured.folder / "agreement.docx")
    parsed = structured.pipeline._parser.parse(structured.source.id, structured.folder / "agreement.docx")
    assert pickle.loads(pickle.dumps(parsed)).structure == parsed.structure


def test_unsupported_files_say_so(env):
    (env.folder / "note.txt").write_text("hello")
    version = _ingest(env)["note.txt"]
    with pytest.raises(build.StructureUnavailable):
        build.build_for_version(env.session_factory, env.pipeline._evidence_manager.store, version,
                                settings=Settings())
