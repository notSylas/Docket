"""`docket import-run`: copy chosen files into the managed source and ingest."""

from __future__ import annotations

import hashlib
import json
import subprocess
import sys
from pathlib import Path

import pytest
from typer.testing import CliRunner

from docket.core.db.models import Source
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.interfaces.cli.context import AppContext
from docket.documents.ingestion import importer
from docket.documents.ingestion.pipeline import FileIngestResult

BACKEND = Path(__file__).resolve().parents[3]


@pytest.fixture()
def ctx(tmp_path):
    data = tmp_path / "data"
    return AppContext.for_testing(data_dir=data, gateway=FakeInferenceGateway())


@pytest.fixture()
def src_dir(tmp_path):
    d = tmp_path / "originals"
    d.mkdir()
    return d


def _run(ctx, paths):
    events: list[dict] = []
    final = importer.run_import(ctx, [Path(p) for p in paths], events.append)
    return final, events


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _sources(ctx):
    with ctx.session_factory() as s:
        return s.query(Source).all()


def _managed(ctx) -> Path:
    return ctx.settings.data_dir / "imports"


def test_single_file(ctx, src_dir):
    f = src_dir / "a.txt"
    f.write_text("Shipping reserve is 420 rupees.\n")
    final, events = _run(ctx, [f])
    assert final["status"] == "succeeded" and final["ingested"] == 1
    assert [e["event"] for e in events] == ["validated", "file", "file", "finished"]
    assert events[1]["phase"] == "start" and events[2]["status"] == "ingested"
    assert events[2]["name"] == "a.txt" and events[2]["chunks"] > 0
    assert (_managed(ctx) / "a.txt").read_text() == f.read_text()
    assert oct(_managed(ctx).stat().st_mode & 0o777) == "0o700"


def test_multiple_files_and_duplicates_collapsed(ctx, src_dir):
    a, b, c = (src_dir / n for n in ("a.txt", "b.md", "c.csv"))
    a.write_text("alpha\n"); b.write_text("# beta\nbody\n"); c.write_text("x,y\n1,2\n")
    final, _ = _run(ctx, [a, b, c, a])
    assert final["accepted"] == 3 and final["ingested"] == 3 and final["status"] == "succeeded"


def test_rejections_and_partial(ctx, src_dir):
    good = src_dir / "good.txt"; good.write_text("hello world\n")
    bad = src_dir / "tool.exe"; bad.write_text("MZ")
    empty = src_dir / "empty.txt"; empty.write_text("")
    final, events = _run(ctx, [good, bad, empty, src_dir / "missing.txt", src_dir])
    files = {f["name"]: f for f in events[0]["files"]}
    assert files["tool.exe"]["reason"] == "unsupported_type" and files["tool.exe"]["message"]
    assert files["empty.txt"]["reason"] == "empty_file"
    assert files["missing.txt"]["reason"] == "not_found"
    assert files[src_dir.name]["reason"] == "not_a_file"
    assert final["status"] == "partial" and final["rejected"] == 4 and final["ingested"] == 1


def test_nothing_accepted_creates_no_source(ctx, src_dir):
    final, events = _run(ctx, [src_dir / "nope.txt"])
    assert final["status"] == "failed" and final["source_id"] is None
    assert [e["event"] for e in events] == ["validated", "finished"]
    assert _sources(ctx) == [] and not _managed(ctx).exists()


def test_idempotent_and_source_reused(ctx, src_dir):
    f = src_dir / "a.txt"; f.write_text("same content\n")
    first, _ = _run(ctx, [f])
    second, events = _run(ctx, [f])
    assert second["unchanged"] == 1 and second["status"] == "succeeded"
    assert second["source_id"] == first["source_id"]
    assert len(_sources(ctx)) == 1
    assert sorted(p.name for p in _managed(ctx).iterdir() if not p.name.startswith(".")) == ["a.txt"]


def test_name_collision_gets_suffix(ctx, src_dir):
    other = src_dir / "sub"; other.mkdir()
    a, b = src_dir / "n.txt", other / "n.txt"
    a.write_text("first\n"); b.write_text("second\n")
    _run(ctx, [a]); final, _ = _run(ctx, [b])
    assert final["ingested"] == 1
    assert sorted(p.name for p in _managed(ctx).iterdir() if not p.name.startswith(".")) == ["n (2).txt", "n.txt"]
    assert (_managed(ctx) / "n.txt").read_text() == "first\n"


def test_failed_file_reported_then_retried(ctx, src_dir, monkeypatch):
    f = src_dir / "a.txt"; f.write_text("some text\n")
    real = ctx.pipeline.run_ingestion_for_paths
    state = {"fail": True}

    def fake(source_id, paths, progress=None, **kw):
        if not state["fail"]:
            return real(source_id, paths, progress=progress, **kw)
        from docket.documents.ingestion.pipeline import ProgressEvent
        for i, p in enumerate(paths, 1):
            progress(ProgressEvent("start", i, len(paths), p))
            progress(ProgressEvent("done", i, len(paths), p, FileIngestResult(
                p, "failed", error=f"failed to parse {p} for source s: file is damaged at {p}")))

    monkeypatch.setattr(ctx.pipeline, "run_ingestion_for_paths", fake)
    final, events = _run(ctx, [f])
    assert final["status"] == "failed" and final["failed"] == 1
    done = [e for e in events if e["event"] == "file" and e["phase"] == "done"][0]
    assert done["status"] == "failed" and done["message"]
    assert str(src_dir) not in json.dumps(events) and str(ctx.settings.data_dir) not in json.dumps(events)
    state["fail"] = False
    final, _ = _run(ctx, [f])  # identical copy exists, still passed to ingestion
    assert final["ingested"] == 1 and final["status"] == "succeeded"


def test_events_hide_paths_and_originals_untouched(ctx, src_dir):
    a = src_dir / "a.txt"; a.write_text("alpha\n")
    b = src_dir / "bad.exe"; b.write_text("x")
    before = (_sha(a), _sha(b))
    _, events = _run(ctx, [a, b])
    blob = json.dumps(events)
    assert str(src_dir) not in blob and str(ctx.settings.data_dir) not in blob
    assert (_sha(a), _sha(b)) == before and a.exists() and b.exists()


def test_safe_name():
    assert "/" not in importer.safe_name("../../etc/x\x00y.txt")
    assert importer.safe_name("../../etc/passwd.txt") == "passwd.txt"
    assert len(importer.safe_name("a" * 500 + ".txt")) <= 200
    assert importer.safe_name(".hidden.txt").startswith("hidden")


def test_cancel_emits_cancelled(ctx, src_dir, monkeypatch):
    f = src_dir / "a.txt"; f.write_text("x y z\n")

    def boom(*a, **k):
        raise KeyboardInterrupt

    monkeypatch.setattr(ctx.pipeline, "run_ingestion_for_paths", boom)
    events: list[dict] = []
    with pytest.raises(KeyboardInterrupt):
        importer.run_import(ctx, [f], events.append)
    assert events[-1]["event"] == "finished" and events[-1]["status"] == "cancelled"


# -- CLI -----------------------------------------------------------------


def test_cli_command_emits_json_lines(ctx, src_dir, tmp_path, monkeypatch, capsys):
    from docket.interfaces.cli import main as cli_main

    f = src_dir / "a.txt"; f.write_text("cli text\n")
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"paths": [str(f)]}))
    monkeypatch.setattr(cli_main, "build_context", lambda: ctx)
    monkeypatch.setattr(importer, "reserve_stdout", lambda: sys.stdout)
    result = CliRunner().invoke(cli_main.app, ["import-run", "--manifest", str(manifest)])
    assert result.exit_code == 0, result.output
    lines = [json.loads(x) for x in result.output.splitlines() if x.startswith("{")]
    assert lines[0]["event"] == "validated" and lines[-1]["status"] == "succeeded"
    assert "import-run" not in CliRunner().invoke(cli_main.app, ["--help"]).output


def test_cli_library_busy_exit_3(ctx, src_dir, tmp_path, monkeypatch):
    from docket.core.writer_lock import WriterLockBusyError
    from docket.interfaces.cli import main as cli_main

    f = src_dir / "a.txt"; f.write_text("cli text\n")
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"paths": [str(f)]}))

    def busy(*a, **k):
        raise WriterLockBusyError({}, 1)

    monkeypatch.setattr(cli_main, "build_context", lambda: ctx)
    monkeypatch.setattr(importer, "reserve_stdout", lambda: sys.stdout)
    monkeypatch.setattr(importer, "run_import", busy)
    result = CliRunner().invoke(cli_main.app, ["import-run", "--manifest", str(manifest)])
    assert result.exit_code == 3
    assert '"code": "library_busy"' in result.output or '"code":"library_busy"' in result.output


def test_cli_bad_manifest_exit_2_subprocess(tmp_path):
    manifest = tmp_path / "m.json"
    manifest.write_text(json.dumps({"paths": [f"/x/{i}.txt" for i in range(201)]}))
    env = {"PATH": "/usr/bin:/bin", "PYTHONPATH": str(BACKEND / "src"),
           "DOCKET_DATA_DIR": str(tmp_path / "data"), "HOME": str(tmp_path)}
    r = subprocess.run([sys.executable, "-m", "docket.interfaces.cli.main", "import-run",
                        "--manifest", str(manifest)], capture_output=True, text=True, env=env)
    out = [json.loads(x) for x in r.stdout.splitlines() if x.strip()]
    assert r.returncode == 2 and out[0]["event"] == "error"
