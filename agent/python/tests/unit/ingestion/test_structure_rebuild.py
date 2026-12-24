"""`docket structure-rebuild` on an isolated synthetic library: no model, no embedding service, no real data.

The library is built in `tmp_path` (never the user's data directory) from DOCX, XLSX and CSV files written by the test.
A stored structure is made "old" by rewriting its builder version, then rebuilt. The rebuild must change nothing but the
structure record: originals, versions, chunks, FTS rows and vector rows stay as they were."""

from __future__ import annotations

import copy
import hashlib
import json
import os
from pathlib import Path
from types import SimpleNamespace

import docx
import openpyxl
import pytest
from sqlalchemy import text
from typer.testing import CliRunner

from docket.core.config import Settings
from docket.knowledge.evidence.structure_store import load_structure, structure_path
from docket.documents.parsing.structure import SCHEMA_VERSION
from docket.knowledge.retrieval.authorization import evidence_scope
from docket.documents.structure import build
from docket.documents.structure.reader import StructureReader
from docket.intelligence.tables.engine import TableEngine

REAL_DATA = (Path.home() / ".local" / "share" / "docket").resolve()


def _write_docx(path: Path, second: bool = False) -> None:
    document = docx.Document()
    document.add_heading("Harbour Ferries Report" if second else "Mareva Ferries Annual Report", 0)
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
    document.save(str(path))


def _write_xlsx(path: Path) -> None:
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Depots"
    for row in [["Depot", "Buses"], ["North", 14], ["South", 9], ["East", 11]]:
        sheet.append(row)
    book.save(path)


def _write_csv(path: Path) -> None:
    path.write_text("Item,Qty,Price\nBolt,100,0.25\nNut,250,0.10\nWasher,400,0.05\n", encoding="utf-8")


def _hash_tree(root: Path) -> dict[str, str]:
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest() for p in sorted(root.rglob("*")) if p.is_file()}


@pytest.fixture()
def lib(env: SimpleNamespace, monkeypatch, tmp_path) -> SimpleNamespace:
    # The data directory of this test is a scratch directory, and the real one must be somewhere else.
    monkeypatch.setenv("DOCKET_DATA_DIR", str(tmp_path / "data"))
    assert Path(os.environ["DOCKET_DATA_DIR"]).resolve() != REAL_DATA
    assert REAL_DATA not in Path(env.folder).resolve().parents
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    monkeypatch.setattr(env.pipeline._parser, "_capture_structure", True)
    env.store = env.pipeline._evidence_manager.store
    env.settings = Settings(structured_evidence=True)
    _write_docx(env.folder / "mareva.docx")
    _write_xlsx(env.folder / "depots.xlsx")
    _write_csv(env.folder / "parts.csv")
    _write_docx(env.folder / "mareva-copy.docx", second=True)
    result = env.pipeline.run_ingestion_for_source(env.source.id)
    assert result.files_failed == 0, [f.error for f in result.file_results]
    with env.session_factory() as session:
        rows = session.execute(text("SELECT id, content_hash FROM evidence_versions")).all()
    env.versions = [r[0] for r in rows]
    assert len(env.versions) == 4
    env.fresh = {v: load_structure(env.store, v, SCHEMA_VERSION) for v in env.versions}
    assert all(r and r["builder_version"] == build.BUILDER_VERSION for r in env.fresh.values())
    return env


def _age(lib, version_id, *, builder="3", strip_context=False) -> dict:
    record = copy.deepcopy(lib.fresh[version_id])
    record["builder_version"] = builder
    if strip_context:
        for table in record["tables"]:
            table.pop("preamble", None)
    path = structure_path(lib.store, version_id, SCHEMA_VERSION)
    path.write_text(json.dumps(record, sort_keys=True, separators=(",", ":")), encoding="utf-8")
    return record


def _document_version(lib) -> str:
    return next(v for v, r in lib.fresh.items() if r["kind"] == "document")


def _documents(lib) -> list[str]:
    return sorted(v for v, r in lib.fresh.items() if r["kind"] == "document")


def _age_all(lib):
    """Age every record; only document records are ever rebuilt (workbooks and CSV have no INT-03 reading)."""
    for v in lib.versions:
        _age(lib, v)


def _snapshot(lib) -> dict:
    """Everything a rebuild must not touch: originals, versions, units, chunks, FTS and vector index."""
    with lib.session_factory() as session:
        q = lambda sql: [tuple(r) for r in session.execute(text(sql)).all()]  # noqa: E731
        snap = {
            "sources": q("SELECT id, path, status FROM sources ORDER BY id"),
            "versions": q("SELECT id, source_id, content_hash, status, file_path, parser_name, parser_version "
                          "FROM evidence_versions ORDER BY id"),
            "units": q("SELECT id, evidence_version_id, locator_json FROM evidence_units ORDER BY id"),
            "chunks": q("SELECT id, evidence_version_id, evidence_unit_id, ordinal, text FROM chunks ORDER BY id"),
            "fts": q("SELECT chunk_id, text, evidence_version_id FROM fts_chunks ORDER BY chunk_id"),
            "fts_map": q("SELECT chunk_id, evidence_version_id FROM fts_chunk_map ORDER BY chunk_id"),
        }
    table = lib.vector.table
    snap["vectors"] = sorted(table.to_arrow().select(["chunk_id"]).column("chunk_id").to_pylist()) if table is not None else []
    snap["originals"] = _hash_tree(lib.folder)
    snap["store_objects"] = _hash_tree(lib.store.root / "objects")
    return snap


def _comparable(record: dict) -> dict:
    record = copy.deepcopy(record)
    record.pop("builder_version", None)
    return record


# ---- the rebuild changes the structure record and nothing else ---------------------------------------------------------
def test_rebuild_leaves_originals_versions_chunks_and_indexes_byte_identical(lib):
    before = _snapshot(lib)
    _age_all(lib)
    result = build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    assert sorted(result["rebuilt"]) == _documents(lib) and len(_documents(lib)) == 2 and result["failed"] == {}
    assert _snapshot(lib) == before


def test_only_document_records_are_rebuilt_other_kinds_are_left_alone(lib):
    _age_all(lib)
    build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    for v in lib.versions:
        stored = load_structure(lib.store, v, SCHEMA_VERSION)
        assert stored["builder_version"] == (build.BUILDER_VERSION if lib.fresh[v]["kind"] == "document" else "3")


def test_rebuild_gives_the_same_record_and_ids_as_the_original_build(lib):
    _age_all(lib)
    build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    for version_id in _documents(lib):
        fresh = lib.fresh[version_id]
        rebuilt = load_structure(lib.store, version_id, SCHEMA_VERSION)
        assert rebuilt["builder_version"] == build.BUILDER_VERSION
        assert rebuilt["identity"]["evidence_version_id"] == version_id          # same version identity
        assert rebuilt["identity"]["source_id"] == fresh["identity"]["source_id"]
        assert rebuilt["identity"]["content_hash"] == fresh["identity"]["content_hash"]
        assert _comparable(rebuilt) == _comparable(fresh)                        # node ids, passages, locators, coverage


def test_second_run_is_a_noop_and_changes_no_file(lib):
    _age_all(lib)
    build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    folder = lib.store.root / "structure"
    after_first = _hash_tree(folder)
    mtimes = {p: p.stat().st_mtime_ns for p in folder.rglob("*.json")}
    assert build.stale_version_ids(lib.store) == []
    again = build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    assert again == {"rebuilt": [], "failed": {}}
    assert _hash_tree(folder) == after_first and {p: p.stat().st_mtime_ns for p in folder.rglob("*.json")} == mtimes
    assert not list(folder.rglob(".tmp-*"))


def test_forcing_a_rebuild_of_current_records_is_idempotent(lib):
    """Even when run again over a current record the bytes are the same (deterministic ids and key order)."""
    version_id = _document_version(lib)
    path = structure_path(lib.store, version_id, SCHEMA_VERSION)
    first = path.read_bytes()
    build.build_for_version(lib.session_factory, lib.store, version_id, settings=lib.settings)
    assert path.read_bytes() == first


# ---- citations --------------------------------------------------------------------------------------------------------
def test_citations_still_resolve_to_the_same_passages_pages_and_locators(lib):
    _age_all(lib)
    build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    reader = StructureReader(lib.session_factory, lib.store)
    with lib.session_factory() as session:
        chunk_ids = {r[0] for r in session.execute(text("SELECT id FROM chunks")).all()}
    linked = 0
    for version_id, fresh in lib.fresh.items():
        rebuilt = load_structure(lib.store, version_id, SCHEMA_VERSION) if version_id in _documents(lib) else fresh
        for old_table, new_table in zip(fresh["tables"], rebuilt["tables"]):
            for old_row, new_row in zip(old_table["rows"], new_table["rows"]):
                assert new_row["passages"] == old_row["passages"] and new_row["locator"] == old_row["locator"]
                assert [c["locator"] for c in new_row["cells"]] == [c["locator"] for c in old_row["cells"]]
                assert set(new_row["passages"]) <= chunk_ids               # every cited passage is a stored chunk
                linked += bool(new_row["passages"])
        for old_block, new_block in zip(fresh["blocks"], rebuilt["blocks"]):
            assert new_block["passages"] == old_block["passages"] and new_block.get("locator") == old_block.get("locator")
    assert linked > 0
    assert reader is not None


# ---- context inherited by the rebuilt record ---------------------------------------------------------------------------
def test_rebuilt_tables_inherit_headers_units_and_the_engine_uses_them(lib):
    version_id = _document_version(lib)
    _age(lib, version_id, strip_context=True)                       # as an older builder left it: no unit context
    assert not any(t.get("preamble") for t in load_structure(lib.store, version_id, SCHEMA_VERSION)["tables"])
    build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    routes, fleet = load_structure(lib.store, version_id, SCHEMA_VERSION)["tables"]
    assert [c["name"] for c in routes["columns"]] == ["Route", "Passengers"]
    assert [c["name"] for c in fleet["columns"]] == ["Vessel", "Cost"]
    assert fleet["preamble"][0]["cells"][fleet["preamble"][0]["block"]] == "Amounts are in millions of euros (EUR)."
    engine = TableEngine(lib.session_factory, lib.store, unit_provenance=False)
    versions = [version_id]
    result = engine.execute({"table": fleet["id"], "operation": "sum", "column": "Cost"}, versions)
    assert result.value == "37.3" and result.unit == "EUR millions"
    result = engine.execute({"table": routes["id"], "operation": "sum", "column": "Passengers"}, versions)
    assert result.value == "240.75" and result.unit == "thousands"


def test_chunks_of_the_rebuilt_document_still_carry_the_table_text(lib):
    """The chunks are not regenerated, so their table text (headers included) is exactly what the first ingestion stored."""
    before = _snapshot(lib)["chunks"]
    _age_all(lib)
    build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    after = _snapshot(lib)["chunks"]
    assert after == before
    joined = " ".join(c[4] for c in after)
    assert "Passengers" in joined and "Cost" in joined and "Qty" in joined


# ---- failure recovery -------------------------------------------------------------------------------------------------
def test_an_exception_while_rebuilding_one_record_leaves_it_and_the_rest_converges(lib, monkeypatch):
    _age_all(lib)
    victim = _documents(lib)[1]
    real = build.build_for_version

    def flaky(session_factory, store, version_id, **kw):
        if version_id == victim:
            raise RuntimeError("injected failure")
        return real(session_factory, store, version_id, **kw)

    monkeypatch.setattr(build, "build_for_version", flaky)
    result = build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    assert list(result["failed"]) == [victim] and "injected failure" in result["failed"][victim]
    assert build.stale_version_ids(lib.store) == [victim]            # the failed one is still stale and still readable
    assert load_structure(lib.store, victim, SCHEMA_VERSION)["builder_version"] == "3"
    monkeypatch.setattr(build, "build_for_version", real)            # rerun
    assert build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)["failed"] == {}
    assert build.stale_version_ids(lib.store) == []
    for v in _documents(lib):
        assert _comparable(load_structure(lib.store, v, SCHEMA_VERSION)) == _comparable(lib.fresh[v])


def test_a_crash_during_the_atomic_write_leaves_no_half_written_record_and_a_rerun_converges(lib, monkeypatch):
    version_id = _document_version(lib)
    old = _age(lib, version_id)
    path = structure_path(lib.store, version_id, SCHEMA_VERSION)
    old_bytes = path.read_bytes()

    def die(*_args, **_kw):
        raise KeyboardInterrupt("killed mid-write")                    # a BaseException, as a kill/interrupt is

    with monkeypatch.context() as m:
        m.setattr("docket.knowledge.evidence.structure_store.os.replace", die)
        with pytest.raises(KeyboardInterrupt):
            build.build_for_version(lib.session_factory, lib.store, version_id, settings=lib.settings)
    assert path.read_bytes() == old_bytes and json.loads(old_bytes)["builder_version"] == old["builder_version"]
    assert not list(path.parent.glob(".tmp-*"))
    assert build.stale_version_ids(lib.store) == [version_id]
    assert build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)["rebuilt"] == [version_id]
    assert _comparable(load_structure(lib.store, version_id, SCHEMA_VERSION)) == _comparable(lib.fresh[version_id])


def test_a_missing_or_changed_original_is_left_as_it_was(lib):
    version_id = _document_version(lib)
    _age(lib, version_id)
    original = lib.folder / "mareva.docx"
    kept = original.read_bytes()
    with lib.session_factory() as session:
        h = session.execute(text("SELECT content_hash FROM evidence_versions WHERE id=:i"), {"i": version_id}).scalar_one()
    # Remove both the referenced file and the content-addressed copy: nothing can be rebuilt, and nothing is damaged.
    objects = [p for p in (lib.store.root / "objects").rglob("*") if p.is_file() and h in p.name]
    moved = {p: p.read_bytes() for p in objects}
    for p in objects:
        p.unlink()
    original.unlink()
    result = build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    assert version_id in result["failed"]
    assert load_structure(lib.store, version_id, SCHEMA_VERSION)["builder_version"] == "3"
    original.write_bytes(kept)
    for p, data in moved.items():
        p.write_bytes(data)
    assert version_id not in build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)["failed"]


# ---- authorization / scope --------------------------------------------------------------------------------------------
@pytest.mark.parametrize("status", ["revoked", "tombstoned", "missing"])
def test_a_source_that_is_no_longer_active_is_not_rebuilt(lib, status):
    version_id = _document_version(lib)
    _age(lib, version_id)
    with lib.session_factory() as session:
        session.execute(text("UPDATE sources SET status=:s WHERE id=(SELECT source_id FROM evidence_versions WHERE id=:i)"),
                        {"s": status, "i": version_id})
        session.commit()
    result = build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    assert version_id in result["failed"] and version_id not in result["rebuilt"]
    assert load_structure(lib.store, version_id, SCHEMA_VERSION)["builder_version"] == "3"


def test_a_rebuild_under_a_narrowed_evidence_scope_never_writes_a_degraded_record(lib):
    """A scope that does not permit the version must not make the rebuild store a record whose passages are all lost."""
    version_id = _document_version(lib)
    _age(lib, version_id)
    with evidence_scope(["some-other-version"]):
        result = build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    stored = load_structure(lib.store, version_id, SCHEMA_VERSION)       # read outside the scope
    if version_id in result["rebuilt"]:
        assert _comparable(stored) == _comparable(lib.fresh[version_id])
    else:
        assert stored["builder_version"] == "3"
    # either way a later unscoped run converges on the same record
    build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    assert _comparable(load_structure(lib.store, version_id, SCHEMA_VERSION)) == _comparable(lib.fresh[version_id])


def test_the_reader_only_serves_versions_inside_its_scope_after_a_rebuild(lib):
    _age_all(lib)
    build.rebuild_stale(lib.session_factory, lib.store, settings=lib.settings)
    outside = [v for v in lib.versions if v != _document_version(lib)]  # includes the other docx
    with evidence_scope(outside):
        assert load_structure(lib.store, _document_version(lib), SCHEMA_VERSION) is None
        assert load_structure(lib.store, outside[0], SCHEMA_VERSION) is not None


# ---- the command ------------------------------------------------------------------------------------------------------
def test_the_command_reports_rebuilds_and_then_has_nothing_to_do(lib, monkeypatch):
    from docket.interfaces.cli import main as cli

    context = SimpleNamespace(store=lib.store, session_factory=lib.session_factory, settings=lib.settings)
    monkeypatch.setattr(cli, "build_context", lambda: context)
    _age_all(lib)
    runner = CliRunner()
    first = runner.invoke(cli.app, ["structure-rebuild", "--limit", "1"])
    assert first.exit_code == 0, first.output
    assert "2 stored document structure(s)" in first.output and "Rebuilt 1; could not rebuild 0." in first.output
    second = runner.invoke(cli.app, ["structure-rebuild"])
    assert "1 stored document structure(s)" in second.output and "Rebuilt 1; could not rebuild 0." in second.output
    third = runner.invoke(cli.app, ["structure-rebuild"])
    assert third.exit_code == 0 and "0 stored document structure(s)" in third.output and "Rebuilt" not in third.output
