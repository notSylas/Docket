"""RI-001 to RI-007, RI-009: what may be read, what is read, and what stays searchable."""
import os

import pytest
from sqlalchemy import select

from docket.core.db.models import Chunk, EvidenceVersion, VersionStatus
from docket.documents.ingestion.ignore import IgnoreRules, IgnoreRulesError, discover
from docket.knowledge.sources import freshness

TEXT = "The committee approved the revised budget on Monday. " * 4
MD = frozenset({".md", ".txt"})


def found(root, **kw):
    return sorted(p.name for p in discover(root, extensions=MD, **kw).files)


def test_a_link_out_of_the_folder_is_not_discovered(tmp_path):
    root, outside = tmp_path / "root", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "secret.txt").write_text(TEXT)
    (root / "a.txt").write_text(TEXT)
    (root / "leak.txt").symlink_to(outside / "secret.txt")
    (root / "alias.txt").symlink_to(root / "a.txt")
    assert found(root) == ["a.txt", "alias.txt"]


@pytest.mark.parametrize("content", [b"\xff\xfe\x00bad", None])
def test_an_unreadable_docketignore_stops_instead_of_ignoring_nothing(tmp_path, content):
    rules = tmp_path / ".docketignore"
    rules.mkdir() if content is None else rules.write_bytes(content)
    with pytest.raises(IgnoreRulesError):
        discover(tmp_path, extensions=MD)


@pytest.mark.parametrize("stored", ["{not json", "[1]", '{"exclude": "private/"}'])
def test_malformed_stored_rules_stop_indexing(tmp_path, stored):
    with pytest.raises(IgnoreRulesError):
        IgnoreRules.for_root(tmp_path, stored)
    assert IgnoreRules.for_root(tmp_path, None).patterns == []


@pytest.mark.parametrize("bounds", [{"max_entries": 3}, {"time_budget_s": 0.0}])
def test_a_bounded_walk_always_advances_past_an_oversized_directory(tmp_path, bounds):
    for folder in ("a", "b", "c"):
        (tmp_path / folder).mkdir()
        for n in range(10):
            (tmp_path / folder / f"{folder}{n}.txt").write_text(TEXT)
    seen, cursor = set(), None
    for _ in range(12):
        report = discover(tmp_path, extensions=MD, start_after=cursor, **bounds)
        seen.update(p.name for p in report.files)
        if not report.incomplete:
            break
        cursor = report.resume_from
    assert not report.incomplete and len(seen) == 30


def versions(env, name):
    with env.session_factory() as s:
        return [v.status for v in s.execute(select(EvidenceVersion).order_by(EvidenceVersion.observed_at)).scalars()
                if v.file_path.endswith(name)]


def texts(env):
    with env.session_factory() as s:
        return " ".join(s.execute(select(Chunk.text).join(EvidenceVersion, Chunk.evidence_version_id == EvidenceVersion.id)
                                  .where(EvidenceVersion.status == VersionStatus.READY)).scalars())


def test_deleted_excluded_and_invalidated_files_stop_being_searchable(env):
    for name, word in (("gone.txt", "alpha"), ("hidden.txt", "bravo"), ("broken.txt", "charlie"), ("kept.txt", "delta")):
        (env.folder / name).write_text(f"{word} {TEXT}")
    env.pipeline.run_ingestion_for_source(env.source.id)
    (env.folder / "gone.txt").unlink()
    (env.folder / ".docketignore").write_text("hidden.txt\n")
    (env.folder / "broken.txt").write_bytes(b"\x00\x01\x02 not text any more")
    env.pipeline.run_ingestion_for_source(env.source.id)
    live = texts(env)
    assert "delta" in live and not any(word in live for word in ("alpha", "bravo", "charlie"))


def test_catch_up_reports_an_excluded_file_and_the_path_run_retires_it(env):
    (env.folder / "a.txt").write_text("alpha " + TEXT)
    (env.folder / "b.txt").write_text("bravo " + TEXT)
    env.pipeline.run_ingestion_for_source(env.source.id)
    (env.folder / ".docketignore").write_text("a.txt\n")
    changes = freshness.catch_up(env.source.id, session_factory=env.session_factory)
    assert [p.name for p in changes.paths] == ["a.txt"]
    env.pipeline.run_ingestion_for_paths(env.source.id, changes.paths, missing="skip")
    assert "alpha" not in texts(env) and "bravo" in texts(env)


def test_an_edit_that_keeps_size_and_mtime_is_noticed(env):
    path = env.folder / "a.txt"
    path.write_text("alpha " + TEXT)
    env.pipeline.run_ingestion_for_source(env.source.id)
    before = path.stat()
    assert freshness.catch_up(env.source.id, session_factory=env.session_factory).paths == []
    path.write_text("omega " + TEXT)
    os.utime(path, ns=(before.st_atime_ns, before.st_mtime_ns))
    assert freshness.catch_up(env.source.id, session_factory=env.session_factory).changed == [path]


def test_a_failed_file_is_retried_later_and_not_forever(env, monkeypatch):
    (env.folder / "a.txt").write_text("alpha " + TEXT)
    monkeypatch.setattr(env.pipeline._index_manager, "upsert_chunks", lambda records: (_ for _ in ()).throw(RuntimeError("no model")))
    env.pipeline.run_ingestion_for_source(env.source.id)
    assert versions(env, "a.txt") == [VersionStatus.FAILED]
    clock = [freshness.time.time()]
    monkeypatch.setattr(freshness.time, "time", lambda: clock[0])
    freshness._retries.clear()
    due = lambda: len(freshness.catch_up(env.source.id, session_factory=env.session_factory).paths)  # noqa: E731
    assert due() == 0          # not straight after failing
    clock[0] += 120
    assert due() == 1
    assert due() == 0          # backing off
    retried = 1
    for _ in range(20):
        clock[0] += 10**6
        retried += due()
    assert retried == freshness._RETRY_MAX


def test_the_indexed_text_is_the_stored_bytes_even_if_the_file_changes_underneath(env, monkeypatch):
    path = env.folder / "a.txt"
    path.write_text("alpha " + TEXT)
    original = env.pipeline._text_parser.parse

    def parse(source_id, file):
        path.write_text("omega " + TEXT)  # the live file changes between storing and parsing
        return original(source_id, file)

    monkeypatch.setattr(env.pipeline._text_parser, "parse", parse)
    env.pipeline.run_ingestion_for_source(env.source.id)
    assert "alpha" in texts(env) and "omega" not in texts(env)


def test_a_file_with_nothing_searchable_says_so(env):
    import openpyxl

    book = openpyxl.Workbook()
    book.active.append(["Item", "Cost"])
    book.save(env.folder / "empty.xlsx")
    env.pipeline.run_ingestion_for_source(env.source.id)
    with env.session_factory() as s:
        digest = s.execute(select(EvidenceVersion.content_hash)).scalar_one()
    assert env.pipeline._evidence_manager.store.read_manifest(digest)["coverage"] == "no_extractable_content"
