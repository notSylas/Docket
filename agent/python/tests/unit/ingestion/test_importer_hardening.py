"""Hardening of `docket import-run`: cancellation, crash recovery, import lock,
safe copy and validation. Everything runs in pytest tmp dirs; nothing outside
the managed folder is ever created, modified or deleted."""

from __future__ import annotations

import errno
import fcntl
import hashlib
import json
import os
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest
from typer.testing import CliRunner

from docket.core.db.models import EvidenceVersion, VersionStatus
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.interfaces.cli.context import AppContext
from docket.documents.ingestion import importer


@pytest.fixture(autouse=True)
def _reset_cancel():
    importer.reset_cancel()
    yield
    importer.reset_cancel()


@pytest.fixture()
def ctx(tmp_path):
    return AppContext.for_testing(data_dir=tmp_path / "data", gateway=FakeInferenceGateway())


@pytest.fixture()
def src_dir(tmp_path):
    d = tmp_path / "originals"
    d.mkdir()
    return d


def _run(ctx, paths):
    events: list[dict] = []
    final = importer.run_import(ctx, [Path(p) for p in paths], events.append)
    return final, events


def _run_interrupted(ctx, paths):
    events: list[dict] = []
    with pytest.raises(KeyboardInterrupt):
        importer.run_import(ctx, [Path(p) for p in paths], events.append)
    return events[-1], events


def _managed(ctx) -> Path:
    return ctx.settings.data_dir / "imports"


def _versions(ctx):
    with ctx.session_factory() as s:
        return {(v.id): (Path(v.file_path).name, v.status) for v in s.query(EvidenceVersion).all()}


def _by_name(ctx):
    return {name: (vid, st) for vid, (name, st) in _versions(ctx).items()}


def _chunks(ctx, name):
    vid = _by_name(ctx)[name][0]
    return len(ctx.pipeline._chunk_writer.chunk_ids_for_version(vid))


def _file_events(events, phase="done"):
    return {e["name"]: e for e in events if e["event"] == "file" and e["phase"] == phase}


def _mk(src_dir, *names):
    out = []
    for n in names:
        f = src_dir / n
        f.write_text(f"Document {n}: the reserve is 42 rupees.\n" * 3)
        out.append(f)
    return out


def _snapshot(dir_: Path):
    return {p.name: hashlib.sha256(p.read_bytes()).hexdigest() for p in dir_.iterdir() if p.is_file()}


# -- cancellation ---------------------------------------------------------


def test_cancel_before_any_file(ctx, src_dir):
    files = _mk(src_dir, "a.txt", "b.txt")
    before = _snapshot(src_dir)
    importer.request_cancel()
    final, events = _run_interrupted(ctx, files)
    done = _file_events(events)
    assert {d["status"] for d in done.values()} == {"cancelled"}
    assert {d["reason"] for d in done.values()} == {"not_started"}
    assert all(d["message"] for d in done.values())
    assert final["status"] == "cancelled" and final["cancelled"] == 2 and final["ingested"] == 0
    assert _versions(ctx) == {}
    assert _snapshot(src_dir) == before


def test_cancel_between_files(ctx, src_dir, monkeypatch):
    files = _mk(src_dir, "a.txt", "b.txt", "c.txt")
    real = ctx.pipeline.run_ingestion_for_paths

    def wrapped(source_id, paths, progress=None, **kw):
        def p(event):
            progress(event)
            if event.kind == "done" and event.index == 1:
                importer.request_cancel()

        return real(source_id, paths, progress=p, **kw)

    monkeypatch.setattr(ctx.pipeline, "run_ingestion_for_paths", wrapped)
    final, events = _run_interrupted(ctx, files)
    done = _file_events(events)
    assert done["a.txt"]["status"] == "ingested"
    assert (done["b.txt"]["status"], done["b.txt"]["reason"]) == ("cancelled", "not_started")
    assert (done["c.txt"]["status"], done["c.txt"]["reason"]) == ("cancelled", "not_started")
    assert final["status"] == "cancelled" and final["ingested"] == 1 and final["cancelled"] == 2
    st = _by_name(ctx)
    assert list(st) == ["a.txt"] and st["a.txt"][1] == VersionStatus.READY
    assert _chunks(ctx, "a.txt") > 0


def _parse_raising_for(ctx, monkeypatch, name, exc):
    real = ctx.pipeline._text_parser.parse

    def parse(source_id, path, *a, **k):
        if Path(path).name == name and state["armed"]:
            raise exc
        return real(source_id, path, *a, **k)

    state = {"armed": True}
    monkeypatch.setattr(ctx.pipeline._text_parser, "parse", parse)
    return state


def test_hard_interrupt_in_file_then_retry(ctx, src_dir, monkeypatch):
    files = _mk(src_dir, "a.txt", "b.txt", "c.txt")
    before = _snapshot(src_dir)
    state = _parse_raising_for(ctx, monkeypatch, "b.txt", KeyboardInterrupt())
    final, events = _run_interrupted(ctx, files)
    done = _file_events(events)
    assert done["a.txt"]["status"] == "ingested"
    assert (done["b.txt"]["status"], done["b.txt"]["reason"]) == ("cancelled", "interrupted")
    assert done["b.txt"]["message"].startswith("Stopped while reading this file")
    assert (done["c.txt"]["status"], done["c.txt"]["reason"]) == ("cancelled", "not_started")
    assert final["status"] == "cancelled"
    st = _by_name(ctx)
    assert st["a.txt"][1] == VersionStatus.READY
    assert st["b.txt"][1] == VersionStatus.FAILED
    assert "c.txt" not in st
    assert not any(s == VersionStatus.PENDING for _, s in _versions(ctx).values())
    assert _chunks(ctx, "b.txt") == 0
    a_chunks, b_id = _chunks(ctx, "a.txt"), st["b.txt"][0]

    state["armed"] = False
    final2, events2 = _run(ctx, files)
    d2 = _file_events(events2)
    assert (d2["a.txt"]["status"], d2["b.txt"]["status"], d2["c.txt"]["status"]) == (
        "unchanged", "ingested", "ingested")
    st2 = _by_name(ctx)
    assert st2["b.txt"] == (b_id, VersionStatus.READY)
    assert len(_versions(ctx)) == 3 and _chunks(ctx, "a.txt") == a_chunks
    final3, _ = _run(ctx, files)
    assert final3["unchanged"] == 3 and len(_versions(ctx)) == 3
    assert _snapshot(src_dir) == before


def test_crash_leaves_pending_then_recovered(ctx, src_dir):
    a, b = _mk(src_dir, "a.txt", "b.txt")
    _run(ctx, [a])
    sid = ctx.source_manager.list_sources()[0].id
    managed_b = _managed(ctx) / "b.txt"
    managed_b.write_bytes(b.read_bytes())
    parser = ctx.pipeline._text_parser
    pending = ctx.evidence_manager.ingest_file(
        sid, managed_b, parser_name=parser.parser_name, parser_version=parser.parser_version)
    assert pending.status == VersionStatus.PENDING
    stale = _managed(ctx) / ".import-99999-1.tmp"
    stale.write_bytes(b"partial")
    a_chunks = _chunks(ctx, "a.txt")

    # A fresh import (of something else) settles the stale PENDING row.
    _run(ctx, [a])
    assert _by_name(ctx)["b.txt"][1] == VersionStatus.FAILED
    assert not stale.exists()
    # Re-importing b completes the same version.
    final, _ = _run(ctx, [b])
    assert final["ingested"] == 1
    assert _by_name(ctx)["b.txt"] == (pending.id, VersionStatus.READY)
    assert len(_versions(ctx)) == 2 and _chunks(ctx, "a.txt") == a_chunks


def test_commit_then_interrupt_reports_ingested(ctx, src_dir, monkeypatch):
    files = _mk(src_dir, "a.txt", "b.txt")
    real = ctx.pipeline._document_hook
    calls = {"n": 0}

    def hook(version_id):
        calls["n"] += 1
        if calls["n"] == 2:
            raise KeyboardInterrupt
        return real(version_id)

    monkeypatch.setattr(ctx.pipeline, "_document_hook", hook)
    final, events = _run_interrupted(ctx, files)
    done = _file_events(events)
    assert done["a.txt"]["status"] == "ingested"
    assert done["b.txt"]["status"] == "ingested" and done["b.txt"]["chunks"] > 0
    assert final["status"] == "cancelled" and final["ingested"] == 2 and final["cancelled"] == 0
    assert all(s == VersionStatus.READY for _, s in _versions(ctx).values())


def test_settle_never_touches_ready_or_files(ctx, src_dir):
    files = _mk(src_dir, "a.txt")
    _run(ctx, files)
    sid = ctx.source_manager.list_sources()[0].id
    managed = _snapshot(_managed(ctx))
    chunks = _chunks(ctx, "a.txt")
    assert importer.settle_interrupted(ctx, sid, _managed(ctx)) == 0
    assert _by_name(ctx)["a.txt"][1] == VersionStatus.READY
    assert _chunks(ctx, "a.txt") == chunks and _snapshot(_managed(ctx)) == managed


# -- import lock ----------------------------------------------------------


def test_import_lock_busy(ctx, src_dir):
    (f,) = _mk(src_dir, "a.txt")
    _managed(ctx).mkdir(parents=True)
    fd = os.open(_managed(ctx) / ".import.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        with pytest.raises(importer.ImportBusyError):
            _run(ctx, [f])
    finally:
        os.close(fd)
    final, _ = _run(ctx, [f])  # released
    assert final["ingested"] == 1
    assert (_managed(ctx) / ".import.lock").exists()  # permanent


def _cli(ctx, monkeypatch, manifest):
    from docket.interfaces.cli import main as cli_main

    monkeypatch.setattr(cli_main, "build_context", lambda: ctx)
    monkeypatch.setattr(importer, "reserve_stdout", lambda: sys.stdout)
    return CliRunner().invoke(cli_main.app, ["import-run", "--manifest", str(manifest)])


def test_cli_import_busy_exit_3(ctx, src_dir, tmp_path, monkeypatch):
    (f,) = _mk(src_dir, "a.txt")
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"paths": [str(f)]}))
    _managed(ctx).mkdir(parents=True)
    fd = os.open(_managed(ctx) / ".import.lock", os.O_RDWR | os.O_CREAT, 0o600)
    fcntl.flock(fd, fcntl.LOCK_EX)
    try:
        result = _cli(ctx, monkeypatch, manifest)
    finally:
        os.close(fd)
    assert result.exit_code == 3
    lines = [json.loads(x) for x in result.output.splitlines() if x.startswith("{")]
    assert lines[-1] == {"event": "error", "code": "import_busy",
                         "message": "Another import is already running"}


@pytest.mark.parametrize("content", [
    "not json", "[]", '{"paths": "x"}', '{"paths": []}', '{"paths": [1]}',
    '{"paths": [""]}', '{"paths": ["/a\\u0000b.txt"]}',
    json.dumps({"paths": [f"/x/{i}.txt" for i in range(201)]}),
])
def test_cli_invalid_manifests_exit_2(ctx, tmp_path, monkeypatch, content):
    manifest = tmp_path / "m.json"
    manifest.write_text(content)
    result = _cli(ctx, monkeypatch, manifest)
    assert result.exit_code == 2
    lines = [json.loads(x) for x in result.output.splitlines() if x.startswith("{")]
    assert lines and lines[0]["event"] == "error"


def test_cli_sigterm_handler_sets_flag_and_arms_timer(ctx, src_dir, tmp_path, monkeypatch):
    import signal

    (f,) = _mk(src_dir, "a.txt")
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"paths": [str(f)]}))
    monkeypatch.setenv(importer.CANCEL_GRACE_ENV, "30")
    seen = {}

    def fake_run(context, paths, emit):
        os.kill(os.getpid(), signal.SIGTERM)
        seen["flag"] = importer.cancel_requested()
        seen["timer"] = signal.getitimer(signal.ITIMER_REAL)[0]
        raise importer.ImportCancelled

    monkeypatch.setattr(importer, "run_import", fake_run)
    result = _cli(ctx, monkeypatch, manifest)
    assert result.exit_code == 130
    assert seen["flag"] and 0 < seen["timer"] <= 30
    assert signal.getitimer(signal.ITIMER_REAL)[0] == 0  # disarmed afterwards


# -- copy hardening -------------------------------------------------------


def _tmp_files(ctx):
    return [p.name for p in _managed(ctx).iterdir() if p.name.endswith(".tmp")]


def test_source_changes_during_copy(ctx, src_dir, monkeypatch):
    a, b = _mk(src_dir, "a.txt", "b.txt")
    real = hashlib.sha256
    state = {"done": False}

    class Wrapped:
        def __init__(self):
            self._h = real()

        def update(self, data):
            self._h.update(data)
            if not state["done"]:
                state["done"] = True
                with a.open("ab") as fh:
                    fh.write(b"more\n")
                os.utime(a, ns=(1, 1))

        def hexdigest(self):
            return self._h.hexdigest()

    monkeypatch.setattr(importer, "hashlib", SimpleNamespace(sha256=Wrapped))
    final, events = _run(ctx, [a, b])
    monkeypatch.undo()
    done = _file_events(events)
    assert done["a.txt"]["status"] == "failed" and done["a.txt"]["reason"] == "copy_failed"
    assert done["a.txt"]["message"] == "The file changed while it was being copied; try again"
    assert done["b.txt"]["status"] == "ingested"
    assert not (_managed(ctx) / "a.txt").exists() and _tmp_files(ctx) == []
    assert a.read_bytes().endswith(b"more\n")  # untouched by the import
    final2, _ = _run(ctx, [a])  # retryable
    assert final2["ingested"] == 1


def _failing_fdopen(monkeypatch, exc, times=1):
    real = os.fdopen
    state = {"left": times}

    class Bad:
        def __init__(self, fh):
            self._fh = fh

        def __enter__(self):
            return self

        def __exit__(self, *a):
            self._fh.close()

        def write(self, data):
            raise exc

    def fake(fd, mode="r", *a, **k):
        fh = real(fd, mode, *a, **k)
        if "w" in mode and state["left"] > 0:
            state["left"] -= 1
            return Bad(fh)
        return fh

    monkeypatch.setattr(importer.os, "fdopen", fake)


def test_enospc_reports_no_space_and_batch_continues(ctx, src_dir, monkeypatch):
    a, b = _mk(src_dir, "a.txt", "b.txt")
    _failing_fdopen(monkeypatch, OSError(errno.ENOSPC, "No space left on device"))
    final, events = _run(ctx, [a, b])
    monkeypatch.undo()
    done = _file_events(events)
    assert done["a.txt"]["reason"] == "no_space"
    assert done["a.txt"]["message"] == "Not enough disk space to import this file"
    assert done["b.txt"]["status"] == "ingested"
    assert _tmp_files(ctx) == [] and not (_managed(ctx) / "a.txt").exists()
    assert final["status"] == "partial"


def test_eacces_maps_to_copy_failed(ctx, src_dir, monkeypatch):
    (a,) = _mk(src_dir, "a.txt")
    _failing_fdopen(monkeypatch, OSError(errno.EROFS, "read-only"))
    _, events = _run(ctx, [a])
    monkeypatch.undo()
    assert _file_events(events)["a.txt"]["reason"] == "copy_failed"


def test_interrupted_copy_leaves_no_tmp(ctx, src_dir, monkeypatch):
    (a,) = _mk(src_dir, "a.txt")
    _failing_fdopen(monkeypatch, KeyboardInterrupt())
    _run_interrupted(ctx, [a])
    monkeypatch.undo()
    assert _tmp_files(ctx) == [] and not (_managed(ctx) / "a.txt").exists()


def test_planted_symlink_not_followed(ctx, src_dir, tmp_path):
    (a,) = _mk(src_dir, "a.txt")
    victim = tmp_path / "victim.txt"
    victim.write_text("do not touch\n")
    _managed(ctx).mkdir(parents=True)
    os.symlink(victim, _managed(ctx) / "a.txt")
    dangling = _managed(ctx) / "b.txt"
    os.symlink(tmp_path / "nowhere.txt", dangling)
    (b,) = _mk(src_dir, "b.txt")
    final, _ = _run(ctx, [a, b])
    assert final["ingested"] == 2
    assert victim.read_text() == "do not touch\n" and not (tmp_path / "nowhere.txt").exists()
    assert (_managed(ctx) / "a.txt").is_symlink() and dangling.is_symlink()
    assert (_managed(ctx) / "a (2).txt").read_bytes() == a.read_bytes()
    assert (_managed(ctx) / "b (2).txt").read_bytes() == b.read_bytes()


def test_no_overwrite_publish_race(ctx, src_dir, monkeypatch):
    (a,) = _mk(src_dir, "a.txt")
    real = importer._publish_no_overwrite

    def racing(tmp, target):
        if target.name == "a.txt":  # someone else takes the name first
            target.write_text("someone else's document\n")
        return real(tmp, target)

    monkeypatch.setattr(importer, "_publish_no_overwrite", racing)
    _run(ctx, [a])
    assert (_managed(ctx) / "a.txt").read_text() == "someone else's document\n"
    assert (_managed(ctx) / "a (2).txt").read_bytes() == a.read_bytes()


def test_repeat_import_no_new_copy(ctx, src_dir):
    (a,) = _mk(src_dir, "a.txt")
    _run(ctx, [a])
    final, _ = _run(ctx, [a])
    assert final["unchanged"] == 1
    assert sorted(p.name for p in _managed(ctx).iterdir() if not p.name.startswith(".")) == ["a.txt"]
    assert len(_versions(ctx)) == 1


def test_same_basename_different_content(ctx, src_dir):
    d1, d2 = src_dir / "one", src_dir / "two"
    d1.mkdir(); d2.mkdir()
    a, b = d1 / "n.txt", d2 / "n.txt"
    a.write_text("first doc\n"); b.write_text("second doc\n")
    final, events = _run(ctx, [a, b])
    assert final["ingested"] == 2
    assert sorted(_by_name(ctx)) == ["n (2).txt", "n.txt"]
    assert not any(e.get("reason") for e in events if e["event"] == "file")


def test_identical_content_different_names_one_document(ctx, src_dir):
    d1, d2 = src_dir / "one", src_dir / "two"
    d1.mkdir(); d2.mkdir()
    a, b = d1 / "a.txt", d2 / "b.txt"
    a.write_text("same bytes\n"); b.write_text("same bytes\n")
    final, events = _run(ctx, [a, b])
    assert final["ingested"] == 1 and final["unchanged"] == 1 and final["status"] == "succeeded"
    assert sorted(_by_name(ctx)) == ["a.txt"] and not (_managed(ctx) / "b.txt").exists()
    b_events = [e for e in events if e["event"] == "file" and e["name"] == "b.txt"]
    assert [e["phase"] for e in b_events] == ["start", "done"]
    assert b_events[1]["status"] == "unchanged"
    assert b_events[1]["message"] == "Same content as another selected file"


# -- validation -----------------------------------------------------------


def _validated(ctx, paths):
    _, events = _run(ctx, paths)
    return {f["name"]: f for f in events[0]["files"]}


def test_missing_unsupported_empty_relative(ctx, src_dir):
    unsupported = src_dir / "x.exe"; unsupported.write_text("MZ")
    empty = src_dir / "e.txt"; empty.write_text("")
    files = _validated(ctx, [src_dir / "gone.txt", unsupported, empty, Path("rel/a.txt")])
    assert files["gone.txt"]["reason"] == "not_found"
    assert files["x.exe"]["reason"] == "unsupported_type"
    assert files["e.txt"]["reason"] == "empty_file"
    assert files["a.txt"]["reason"] == "not_found"


@pytest.mark.skipif(hasattr(os, "geteuid") and os.geteuid() == 0, reason="root ignores modes")
def test_unreadable(ctx, src_dir):
    (f,) = _mk(src_dir, "a.txt")
    f.chmod(0)
    try:
        assert _validated(ctx, [f])["a.txt"]["reason"] == "unreadable"
    finally:
        f.chmod(0o600)


def test_symlinks(ctx, src_dir, tmp_path):
    (real,) = _mk(src_dir, "real.txt")
    ok = src_dir / "link.txt"; os.symlink(real, ok)
    exe = src_dir / "tool.exe"; exe.write_text("MZ")
    bad = src_dir / "x.txt"; os.symlink(exe, bad)
    secret = src_dir / "secret"; secret.write_text("password\n")
    sneaky = src_dir / "s.txt"; os.symlink(secret, sneaky)
    loop_a, loop_b = src_dir / "la.txt", src_dir / "lb.txt"
    os.symlink(loop_b, loop_a); os.symlink(loop_a, loop_b)
    d = src_dir / "adir"; d.mkdir()
    dirlink = src_dir / "d.txt"; os.symlink(d, dirlink)
    final, events = _run(ctx, [ok, bad, sneaky, loop_a, dirlink])
    files = {f["name"]: f for f in events[0]["files"]}
    assert files["link.txt"]["status"] == "accepted"
    assert files["x.txt"]["reason"] == "unsupported_type"
    assert files["s.txt"]["reason"] == "unsupported_type"
    assert files["la.txt"]["reason"] == "not_found"
    assert files["d.txt"]["reason"] == "not_a_file"
    assert final["ingested"] == 1
    copied = _managed(ctx) / "link.txt"
    assert copied.read_bytes() == real.read_bytes() and not copied.is_symlink()
    assert not (_managed(ctx) / "secret").exists() and not (_managed(ctx) / "s.txt").exists()


def test_fifo_rejected(ctx, src_dir):
    fifo = src_dir / "p.txt"
    os.mkfifo(fifo)
    assert _validated(ctx, [fifo])["p.txt"]["reason"] == "not_a_file"


@pytest.mark.parametrize("hostile", [
    "../x.txt", "../../etc/passwd", "..", ".", "a/../../b.txt", "..\\..\\x.txt",
    ".hidden.txt", "...", "a\x00b.txt", "a" * 600 + ".txt", "résumé 报告 📄.txt", "con:?*.txt", "",
])
def test_safe_name_stays_inside_folder(tmp_path, hostile):
    folder = tmp_path / "imports"
    folder.mkdir()
    name = importer.safe_name(hostile)
    assert name and "/" not in name and "\\" not in name and "\x00" not in name
    assert len(name.encode()) <= 200 and not name.startswith(".")
    assert (folder / name).resolve().parent == folder.resolve()


def test_unicode_and_hostile_names_copied_inside(ctx, src_dir):
    f = src_dir / "résumé 报告.txt"
    f.write_text("unicode content here\n")
    long = src_dir / ("n" * 240 + ".txt")
    long.write_text("long name content\n")
    wide = src_dir / ("报" * 80 + ".txt")
    wide.write_text("wide char name content\n")
    dot = src_dir / ".dot.txt"
    dot.write_text("dot content\n")
    final, _ = _run(ctx, [f, long, wide, dot])
    assert final["ingested"] == 4
    root = _managed(ctx).resolve()
    for p in _managed(ctx).iterdir():
        assert p.resolve().parent == root


def test_no_paths_outside_managed_folder_modified(ctx, src_dir, tmp_path, monkeypatch):
    files = _mk(src_dir, "a.txt", "b.txt")
    before = _snapshot(src_dir)
    state = _parse_raising_for(ctx, monkeypatch, "b.txt", KeyboardInterrupt())
    _run_interrupted(ctx, files)
    state["armed"] = False
    _run(ctx, files)
    assert _snapshot(src_dir) == before
    assert sorted(p.name for p in src_dir.iterdir()) == ["a.txt", "b.txt"]
