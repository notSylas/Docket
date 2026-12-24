"""The PDF table repair changes what new PDF reads produce, never what is already indexed."""

from __future__ import annotations

import shutil

import pytest
from sqlalchemy import select

from docket.core.config import Settings
from docket.core.db.models import Chunk, ChunkRecipe as RecipeRow, EvidenceVersion, VersionStatus
from docket.documents.parsing.docling_wrapper import ParsedDocument
from docket.documents.parsing import recipes
from docket.documents.parsing.recipes import PDF_TABLE_REPAIR, PDF_TABLE_REPAIR_PAST
from docket.knowledge.sources.manager import SourceManager
from conftest import _write_docx
from test_page_images_optional import _pipeline


class Parser:
    """Stands in for Docling: the "repair" is visible in the text it returns."""

    parser_name = "fake-docling"
    parser_version = "1"

    def __init__(self, repaired):
        self.repaired, self.calls = repaired, []

    def parse(self, source_id, path):
        self.calls.append(path.name)
        body = path.read_bytes().decode(errors="ignore")[-60:]
        text = ("repaired " if self.repaired else "original ") + path.suffix + " " + body
        return ParsedDocument(text=text, source_path=path, parser_name=self.parser_name,
                              parser_version=self.parser_version, text_with_page_markers=text)


def _pdf(path, words):
    path.write_bytes(b"%PDF-1.4\n% " + words.encode() + b"\n%%EOF\n")


def _open(engine, tmp_path, repair, chunk_settings=None):
    parser = Parser(repair)
    sf, pipeline = _pipeline(engine, tmp_path, parser, Settings(pdf_table_repair=repair))
    return sf, pipeline, parser


def _library(sf):
    with sf() as s:
        out = {}
        for c, v in s.execute(select(Chunk, EvidenceVersion).join(
                EvidenceVersion, Chunk.evidence_version_id == EvidenceVersion.id)).all():
            if v.status == VersionStatus.READY:
                name = v.file_path.rsplit("/", 1)[-1]
                splitter = s.get(RecipeRow, c.chunk_recipe_id).splitter
                out.setdefault(name, set()).add((c.id, c.text, splitter.endswith(PDF_TABLE_REPAIR)))
        return out


def _indexed_before_the_repair(engine, tmp_path):
    sf, old, _ = _open(engine, tmp_path, repair=False)
    folder = tmp_path / "docs"
    folder.mkdir()
    source = SourceManager(sf).register_source(folder)
    _pdf(folder / "old.pdf", "alpha register")
    _write_docx(folder / "memo.docx", "H", "body text")
    assert old.run_ingestion_for_source(source.id).status == "succeeded"
    return folder, source


def test_upgrading_leaves_indexed_documents_alone(migrated_sqlite_engine, tmp_path):
    folder, source = _indexed_before_the_repair(migrated_sqlite_engine, tmp_path)
    sf, new, parser = _open(migrated_sqlite_engine, tmp_path, repair=True)
    before = _library(sf)

    assert new.find_stale_versions(source.id) == []
    assert new.rechunk_source(source.id, dry_run=True).candidates == []
    new.rechunk_source(source.id)
    new.run_ingestion_for_source(source.id)          # re-reading the folder, nothing changed

    assert _library(sf) == before and parser.calls == []
    assert not any(repaired for chunks in before.values() for *_rest, repaired in chunks)


def test_new_and_changed_pdfs_use_the_repair_and_say_so(migrated_sqlite_engine, tmp_path):
    folder, source = _indexed_before_the_repair(migrated_sqlite_engine, tmp_path)
    sf, new, parser = _open(migrated_sqlite_engine, tmp_path, repair=True)
    before = _library(sf)
    shutil.copy(folder / "old.pdf", folder / "copy.pdf")      # same bytes as an old extraction
    _pdf(folder / "new.pdf", "beta register")
    _write_docx(folder / "other.docx", "H", "other text")

    new.run_ingestion_for_source(source.id)

    after = _library(sf)
    assert after["old.pdf"] == before["old.pdf"]
    for name in ("copy.pdf", "new.pdf"):
        assert all(repaired and text.startswith("repaired") for _id, text, repaired in after[name]), name
    assert sorted(parser.calls) == ["copy.pdf", "new.pdf", "other.docx"]   # the old read was not cloned
    assert not any(repaired for *_rest, repaired in after["other.docx"])
    assert new.find_stale_versions(source.id) == []

    _pdf(folder / "old.pdf", "alpha register revised")
    new.run_ingestion_for_source(source.id)
    assert all(repaired for *_rest, repaired in _library(sf)["old.pdf"])


def test_turning_the_repair_off_again_keeps_repaired_documents(migrated_sqlite_engine, tmp_path):
    folder, source = _indexed_before_the_repair(migrated_sqlite_engine, tmp_path)
    sf, new, _ = _open(migrated_sqlite_engine, tmp_path, repair=True)
    _pdf(folder / "new.pdf", "beta register")
    new.run_ingestion_for_source(source.id)
    before = _library(sf)

    sf, back, parser = _open(migrated_sqlite_engine, tmp_path, repair=False)
    assert back.find_stale_versions(source.id) == []
    back.run_ingestion_for_source(source.id)

    assert _library(sf) == before and parser.calls == []
    _pdf(folder / "later.pdf", "gamma register")
    back.run_ingestion_for_source(source.id)
    assert not any(repaired for *_rest, repaired in _library(sf)["later.pdf"])


@pytest.mark.parametrize("mark", PDF_TABLE_REPAIR_PAST)
def test_documents_read_by_an_earlier_repair_stay_current_and_untouched(
        migrated_sqlite_engine, tmp_path, monkeypatch, mark):
    folder = tmp_path / "docs"
    folder.mkdir()
    sf, earlier, _ = _open(migrated_sqlite_engine, tmp_path, repair=True)
    source = SourceManager(sf).register_source(folder)
    _pdf(folder / "old.pdf", "alpha register")
    monkeypatch.setattr(recipes, "PDF_TABLE_REPAIR", mark)
    assert earlier.run_ingestion_for_source(source.id).status == "succeeded"
    monkeypatch.undo()

    sf, new, parser = _open(migrated_sqlite_engine, tmp_path, repair=True)
    before = _library(sf)
    assert new.find_stale_versions(source.id) == []
    new.rechunk_source(source.id)
    new.run_ingestion_for_source(source.id)
    assert _library(sf) == before and parser.calls == []
    shutil.copy(folder / "old.pdf", folder / "copy.pdf")      # read afresh, with today's repair
    new.run_ingestion_for_source(source.id)
    assert parser.calls == ["copy.pdf"]
    assert all(repaired for *_rest, repaired in _library(sf)["copy.pdf"])


def test_a_real_recipe_change_still_marks_both_kinds_of_pdf_stale(migrated_sqlite_engine, tmp_path):
    folder, source = _indexed_before_the_repair(migrated_sqlite_engine, tmp_path)
    sf, new, _ = _open(migrated_sqlite_engine, tmp_path, repair=True)
    _pdf(folder / "new.pdf", "beta register")
    new.run_ingestion_for_source(source.id)
    from dataclasses import replace

    new._recipes["docling"] = replace(new._recipes["docling"], chunk_size=300)

    assert {c.path.name for c in new.find_stale_versions(source.id)} == {"old.pdf", "new.pdf", "memo.docx"}
