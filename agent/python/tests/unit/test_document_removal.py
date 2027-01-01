"""Removing one document: it cannot be retrieved afterwards, its bytes are gone from the data directory, the user's own file
is untouched, an interrupted removal finishes, and other documents survive. Real ingestion pipeline on scratch storage with a
deterministic embedder; no model is called."""
from __future__ import annotations

from pathlib import Path

import pytest

from sqlalchemy import select

from tests import needs
from docket.core.db.models import Chunk, EvidenceVersion, VersionStatus
from docket.knowledge.sources import removal
from docket.knowledge.sources.documents import list_documents

CANARY = "zebrafinch"


@pytest.fixture
def ctx(tmp_path, monkeypatch):
    monkeypatch.setenv("DOCKET_DATA_DIR", str(tmp_path / "data"))
    from docket.interfaces.cli.context import build_context

    context = build_context()
    vector = lambda text: [1.0] + [0.0] * 1023
    monkeypatch.setattr(context.gateway, "embed", vector)
    monkeypatch.setattr(context.gateway, "embed_batch", lambda texts: [vector(t) for t in texts])
    yield context
    context.engine.dispose()


def library(ctx, tmp_path) -> tuple[Path, str]:
    folder = tmp_path / "userfiles"
    folder.mkdir()
    (folder / "secret.txt").write_text(f"The {CANARY} agreement has a notice period of 45 days.\n")
    (folder / "keep.txt").write_text("The heron handbook grants 18 days of annual leave.\n")
    source = ctx.source_manager.register_source(folder)
    ctx.pipeline.run_ingestion_for_source(source.id)
    return folder, source.id


def doc_id(ctx, name: str) -> str:
    return next(d["document_id"] for d in list_documents(ctx.session_factory)["documents"] if d["name"] == name)


def keyword_hits(ctx, word: str) -> int:
    from docket.knowledge.retrieval.hybrid import fts_search

    return len(fts_search(ctx.engine, word, 10))


def vector_rows(ctx) -> str:
    return str(ctx.vector_writer.table.to_arrow().to_pylist())


def bytes_holding(root: Path, word: str) -> list[str]:
    return [str(p.relative_to(root)) for p in root.rglob("*") if p.is_file() and word.encode() in p.read_bytes()]


@needs.sandbox
def test_removed_document_cannot_be_recovered_and_others_survive(ctx, tmp_path):
    folder, source_id = library(ctx, tmp_path)
    data = Path(ctx.settings.data_dir)
    assert keyword_hits(ctx, CANARY) and bytes_holding(data, CANARY)

    done = removal.remove_document(ctx, doc_id(ctx, "secret.txt"))

    assert done.outcome == "removed" and done.original_kept and done.version_ids
    assert (folder / "secret.txt").read_text().startswith(f"The {CANARY}")  # the user's file is not Docket's to delete
    assert keyword_hits(ctx, CANARY) == 0 and CANARY not in vector_rows(ctx)
    assert bytes_holding(data, CANARY) == []
    assert [d["name"] for d in list_documents(ctx.session_factory)["documents"]] == ["keep.txt"]
    assert keyword_hits(ctx, "heron") == 1
    assert removal.pending_removals(ctx) == []


def test_a_rescan_does_not_bring_a_removed_folder_file_back(ctx, tmp_path):
    _, source_id = library(ctx, tmp_path)
    removal.remove_document(ctx, doc_id(ctx, "secret.txt"))
    ctx.pipeline.run_ingestion_for_source(source_id)
    assert keyword_hits(ctx, CANARY) == 0
    assert [d["name"] for d in list_documents(ctx.session_factory)["documents"]] == ["keep.txt"]


@needs.sandbox
@pytest.mark.parametrize("step", ["delete_structures", "_compact"])
def test_an_interrupted_removal_never_serves_the_document_and_finishes_later(ctx, tmp_path, monkeypatch, step):
    library(ctx, tmp_path)
    target = doc_id(ctx, "secret.txt")
    real = getattr(removal, step)

    def die(*a, **k):
        raise OSError("power cut")

    monkeypatch.setattr(removal, step, die)
    with pytest.raises(OSError):
        removal.remove_document(ctx, target)
    assert keyword_hits(ctx, CANARY) == 0 and len(removal.pending_removals(ctx)) == 1
    monkeypatch.setattr(removal, step, real)
    assert removal.resume_removals(ctx) == 1
    assert bytes_holding(Path(ctx.settings.data_dir), CANARY) == [] and removal.pending_removals(ctx) == []
    with ctx.session_factory() as session:
        assert {v.status for v in session.query(EvidenceVersion)} == {VersionStatus.READY}


@needs.sandbox
def test_imported_copy_is_deleted_and_the_original_is_not(ctx, tmp_path):
    from docket.documents.ingestion.importer import MANAGED_DIRNAME, run_import

    original = tmp_path / "notes.txt"
    original.write_text(f"{CANARY} payroll figures: 4100.\n")
    run_import(ctx, [original], lambda event: None)
    copy = Path(ctx.settings.data_dir) / MANAGED_DIRNAME / "notes.txt"
    assert copy.is_file()

    done = removal.remove_document(ctx, doc_id(ctx, "notes.txt"))

    assert done.outcome == "removed" and not done.original_kept
    assert not copy.exists() and original.read_text().startswith(CANARY)
    assert bytes_holding(Path(ctx.settings.data_dir), CANARY) == []
    run_import(ctx, [original], lambda event: None)  # importing it again is a new, explicit choice
    assert keyword_hits(ctx, CANARY) == 1


def test_compaction_drops_deleted_words_from_the_document_level_index_too(ctx, tmp_path):
    from sqlalchemy import text

    library(ctx, tmp_path)
    word = "quillback"
    with ctx.engine.begin() as conn:
        conn.execute(text("INSERT INTO fts_documents(rowid, doc_text, meta) VALUES (999, :w, '')"), {"w": word})
    with ctx.engine.begin() as conn:
        conn.execute(text("DELETE FROM fts_documents WHERE rowid = 999"))

    removal._compact(ctx)

    assert bytes_holding(Path(ctx.settings.data_dir), word) == []


def test_unknown_and_malformed_ids_change_nothing(ctx, tmp_path):
    library(ctx, tmp_path)
    for bad in ("doc_" + "0" * 32, "../../etc/passwd", "doc_x", ""):
        assert removal.remove_document(ctx, bad).outcome == "not_found"
    assert len(list_documents(ctx.session_factory)["documents"]) == 2


@needs.sandbox
def test_removal_destroys_feedback_that_quoted_the_document(ctx, tmp_path):
    """SAF-31: saved questions and answers kept the removed document's content."""
    from docket.operations.feedback import FeedbackStore

    library(ctx, tmp_path)
    store = FeedbackStore(ctx.settings.data_dir, enabled=True)
    with ctx.session_factory() as session:
        rows = session.execute(select(Chunk.id, Chunk.evidence_version_id, Chunk.text)).all()
    for chunk_id, version_id, body in rows:
        store.capture("what does it say", "it says " + body, [{"chunk_id": chunk_id, "evidence_version_id": version_id}], "good")
    target = store.items()[0]
    removed_version = target["citations"][0]["evidence_version_id"]
    with ctx.session_factory() as session:
        name = Path(session.get(EvidenceVersion, removed_version).file_path).name
    before = len(store.items())
    assert removal.remove_document(ctx, doc_id(ctx, name)).outcome == "removed"
    left = store.items()
    assert len(left) < before and all(i["citations"][0]["evidence_version_id"] != removed_version for i in left)
    assert target["answer"][:40] not in store.path.read_text()
