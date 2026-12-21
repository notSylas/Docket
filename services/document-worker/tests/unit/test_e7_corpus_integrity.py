"""The E7 harness' read-only corpus-integrity check (`harness.corpus_integrity`): a scratch library must hold each
document once. Production de-duplication is not involved."""

from __future__ import annotations

import importlib.util
import sqlite3
from pathlib import Path

import pytest

# Loaded by path under its own name: `tests/e2e` has a `harness` module too, and whichever was imported first would win.
_spec = importlib.util.spec_from_file_location("e7_harness", Path(__file__).resolve().parents[4] / "evals" / "e7_qualification" / "harness.py")
harness = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(harness)

EXPECTED = {"a.pdf": "ha", "b.csv": "hb"}


def _db(tmp_path, sources=1, versions=(("v1", "/w/docs/a.pdf", "ha", "READY", 3), ("v2", "/w/docs/b.csv", "hb", "READY", 2))):
    path = tmp_path / "lib.sqlite3"
    con = sqlite3.connect(path)
    con.execute("CREATE TABLE sources (id TEXT)")
    con.execute("CREATE TABLE evidence_versions (id TEXT, file_path TEXT, content_hash TEXT, status TEXT)")
    con.execute("CREATE TABLE chunks (id TEXT, evidence_version_id TEXT)")
    con.executemany("INSERT INTO sources VALUES (?)", [(f"s{i}",) for i in range(sources)])
    for vid, p, h, st, n in versions:
        con.execute("INSERT INTO evidence_versions VALUES (?,?,?,?)", (vid, p, h, st))
        con.executemany("INSERT INTO chunks VALUES (?,?)", [(f"{vid}c{i}", vid) for i in range(n)])
    con.commit()
    con.close()
    return path


def test_a_clean_library_has_no_problems(tmp_path):
    assert harness.corpus_integrity(_db(tmp_path), EXPECTED) == []


def test_a_second_import_that_registers_the_folder_again_is_caught(tmp_path):
    dup = (("v1", "/w/docs/a.pdf", "ha", "READY", 3), ("v2", "/w/docs/b.csv", "hb", "READY", 2),
           ("v3", "/w/docs/a.pdf", "ha", "READY", 3), ("v4", "/w/docs/b.csv", "hb", "READY", 2))
    problems = harness.corpus_integrity(_db(tmp_path, sources=2, versions=dup), EXPECTED)
    assert "2 sources are registered (one import should register one)" in problems
    assert "a.pdf: 2 READY versions" in problems and "b.csv: 2 READY versions" in problems


@pytest.mark.parametrize("versions, expected_text", [
    ((("v1", "/w/docs/a.pdf", "ha", "READY", 3),), "b.csv: not in the library"),
    ((("v1", "/w/docs/a.pdf", "ha", "READY", 3), ("v2", "/w/docs/b.csv", "hb", "FAILED", 0)), "b.csv: version is FAILED"),
    ((("v1", "/w/docs/a.pdf", "ha", "READY", 0), ("v2", "/w/docs/b.csv", "hb", "READY", 2)), "a.pdf: READY with no chunks"),
    ((("v1", "/w/docs/a.pdf", "CHANGED", "READY", 3), ("v2", "/w/docs/b.csv", "hb", "READY", 2)), "a.pdf: content hash differs from the spec"),
    ((("v1", "/w/docs/a.pdf", "ha", "READY", 3), ("v2", "/w/docs/b.csv", "hb", "READY", 2), ("v3", "/w/docs/stray.txt", "hs", "READY", 1)), "stray.txt: not in the corpus spec"),
])
def test_other_corpus_problems_are_named(tmp_path, versions, expected_text):
    assert expected_text in harness.corpus_integrity(_db(tmp_path, versions=versions), EXPECTED)


def test_two_files_with_identical_content_are_reported(tmp_path):
    versions = (("v1", "/w/docs/a.pdf", "ha", "READY", 3), ("v2", "/w/docs/a copy.pdf", "ha", "READY", 3))
    problems = harness.corpus_integrity(_db(tmp_path, versions=versions), {"a.pdf": "ha", "a copy.pdf": "ha"})
    assert any("identical content" in p for p in problems)


def test_the_check_only_reads(tmp_path):
    path = _db(tmp_path)
    before = path.read_bytes()
    harness.corpus_integrity(path, EXPECTED)
    assert path.read_bytes() == before
