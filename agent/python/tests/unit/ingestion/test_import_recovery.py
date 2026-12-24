"""`docket import-run --recover-only`: startup reconciliation of an interrupted managed import.
Scratch data dirs only."""

from __future__ import annotations

import json
import subprocess
import sys
import textwrap
from pathlib import Path

import pytest
from sqlalchemy import text
from typer.testing import CliRunner

from docket.core.db.models import EvidenceVersion, VersionStatus
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.interfaces.cli import main as cli_main
from docket.interfaces.cli.context import AppContext
from docket.documents.ingestion import importer


@pytest.fixture()
def ctx(tmp_path):
    return AppContext.for_testing(data_dir=tmp_path / "data", gateway=FakeInferenceGateway())


@pytest.fixture()
def src_dir(tmp_path):
    d = tmp_path / "originals"
    d.mkdir()
    return d


def _mk(src_dir, *names):
    out = []
    for n in names:
        f = src_dir / n
        f.write_text(f"Document {n} says the reserve is 420 rupees.\n")
        out.append(f)
    return out


def _managed(ctx) -> Path:
    return ctx.settings.data_dir / "imports"


def _states(ctx):
    with ctx.session_factory() as s:
        return {Path(v.file_path).name: (v.id, v.status) for v in s.query(EvidenceVersion)}


def _chunk_counts(ctx):
    with ctx.engine.connect() as c:
        return dict(c.execute(text("SELECT evidence_version_id, COUNT(*) FROM chunks GROUP BY 1")).all())


def _tree(folder: Path):
    return {p.name: p.read_bytes() for p in folder.iterdir() if p.is_file() and p.name != ".import.lock"}


def _crash_left_pending(ctx, src_dir):
    """a.txt is imported; b.txt is left PENDING with a stale temp copy, as a killed importer would."""
    a, b = _mk(src_dir, "a.txt", "b.txt")
    importer.run_import(ctx, [a], lambda e: None)
    sid = ctx.source_manager.list_sources()[0].id
    managed_b = _managed(ctx) / "b.txt"
    managed_b.write_bytes(b.read_bytes())
    parser = ctx.pipeline._text_parser
    pending = ctx.evidence_manager.ingest_file(
        sid, managed_b, parser_name=parser.parser_name, parser_version=parser.parser_version)
    assert pending.status == VersionStatus.PENDING
    stale = _managed(ctx) / ".import-99999-1.tmp"
    stale.write_bytes(b"partial")
    return a, b, pending.id, stale


def test_recovers_pending_once_and_reimport_completes(ctx, src_dir):
    a, b, pending_id, stale = _crash_left_pending(ctx, src_dir)
    ready_id = _states(ctx)["a.txt"][0]
    chunks = _chunk_counts(ctx)
    files = _tree(_managed(ctx)) | {}
    files.pop(stale.name)

    assert importer.recover_managed(ctx) == ("ok", 1)
    st = _states(ctx)
    assert st["b.txt"] == (pending_id, VersionStatus.FAILED)
    assert st["a.txt"] == (ready_id, VersionStatus.READY)
    assert _chunk_counts(ctx) == chunks and not stale.exists()
    assert _tree(_managed(ctx)) == files                      # no imported document touched
    assert importer.recover_managed(ctx) == ("ok", 0)         # idempotent
    assert _states(ctx) == st

    final = importer.run_import(ctx, [b], lambda e: None)
    assert final["ingested"] == 1 and _states(ctx)["b.txt"] == (pending_id, VersionStatus.READY)


def test_busy_when_the_lock_is_held_by_a_live_process(ctx, src_dir, tmp_path):
    _a, _b, pending_id, stale = _crash_left_pending(ctx, src_dir)
    holder = subprocess.Popen(
        [sys.executable, "-c", textwrap.dedent(f"""
            import fcntl, os, sys
            fd = os.open({str(_managed(ctx) / '.import.lock')!r}, os.O_RDWR | os.O_CREAT, 0o600)
            fcntl.flock(fd, fcntl.LOCK_EX)
            print("held", flush=True)
            sys.stdin.read()
        """)],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True,
    )
    try:
        assert holder.stdout.readline().strip() == "held"
        before = _states(ctx)
        assert importer.recover_managed(ctx) == ("busy", 0)
        assert _states(ctx) == before and before["b.txt"] == (pending_id, VersionStatus.PENDING)
        assert stale.exists()                                  # a running import's files are not disturbed
    finally:
        holder.stdin.close()
        holder.wait(timeout=10)
    assert importer.recover_managed(ctx) == ("ok", 1)          # lock released: now it settles


def test_never_touches_ready_text_ready_superseded(ctx, src_dir):
    (a,) = _mk(src_dir, "a.txt")
    importer.run_import(ctx, [a], lambda e: None)
    with ctx.session_factory() as s:
        vid = s.query(EvidenceVersion).one().id
    for status in ("TEXT_READY", "SUPERSEDED", "READY", "FAILED"):
        with ctx.engine.begin() as c:
            c.execute(text("UPDATE evidence_versions SET status=:s WHERE id=:i"), {"s": status, "i": vid})
        chunks = _chunk_counts(ctx)
        assert importer.recover_managed(ctx) == ("ok", 0)
        assert _chunk_counts(ctx) == chunks and chunks[vid] > 0
        assert _states(ctx)["a.txt"][1].name == status


def test_empty_library_does_nothing_and_creates_nothing(ctx):
    assert importer.recover_managed(ctx) == ("ok", 0)
    assert not _managed(ctx).exists() and ctx.source_manager.list_sources() == []
    _managed(ctx).mkdir()                                       # folder but no source
    assert importer.recover_managed(ctx) == ("ok", 0)
    assert ctx.source_manager.list_sources() == []


def test_cli_recover_only_events(ctx, src_dir, monkeypatch):
    _crash_left_pending(ctx, src_dir)
    monkeypatch.setattr(cli_main, "build_context", lambda: ctx)
    monkeypatch.setattr(importer, "reserve_stdout", lambda: sys.stdout)

    def run():
        r = CliRunner().invoke(cli_main.app, ["import-run", "--recover-only"])
        assert r.exit_code == 0, r.output
        return [json.loads(x) for x in r.output.splitlines() if x.startswith("{")]

    assert run() == [{"event": "recovery", "status": "ok", "recovered": 1}]
    assert run() == [{"event": "recovery", "status": "ok", "recovered": 0}]
    bad = CliRunner().invoke(cli_main.app, ["import-run"])           # still needs a manifest otherwise
    assert bad.exit_code == 2


def test_cli_recover_only_busy_event(ctx, src_dir, monkeypatch):
    monkeypatch.setattr(cli_main, "build_context", lambda: ctx)
    monkeypatch.setattr(importer, "reserve_stdout", lambda: sys.stdout)
    monkeypatch.setattr(importer, "recover_managed", lambda c: ("busy", 0))
    r = CliRunner().invoke(cli_main.app, ["import-run", "--recover-only"])
    assert r.exit_code == 0
    assert json.loads(r.output.strip().splitlines()[-1]) == {"event": "recovery", "status": "busy", "recovered": 0}
