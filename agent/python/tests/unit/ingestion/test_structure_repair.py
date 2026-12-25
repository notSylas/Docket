"""RI-057: a failed structure capture is recorded and repaired on a later unchanged pass, without re-embedding."""

from __future__ import annotations

from types import SimpleNamespace

from docket.core.config import Settings
from docket.documents.structure import build


def test_failed_capture_is_retried_for_an_unchanged_file(env: SimpleNamespace, monkeypatch) -> None:
    monkeypatch.setattr(env.pipeline, "_settings", Settings(structured_evidence=True))
    (env.folder / "t.csv").write_text("Crate,Mass\nc1,4\nc2,5\n")
    real_capture, calls = build.capture, []

    def fail(*args, **kwargs):
        raise OSError("synthetic transient failure")

    monkeypatch.setattr(build, "capture", fail)
    [first] = env.pipeline.run_ingestion_for_source(env.source.id).file_results
    assert first.status == "ingested"

    built = []
    monkeypatch.setattr(build, "capture", real_capture)
    monkeypatch.setattr(build, "build_for_version", lambda *a, **k: built.append(a[2]))
    for _ in range(2):
        [again] = env.pipeline.run_ingestion_for_source(env.source.id).file_results
        assert again.status == "unchanged"
    assert len(built) == 1  # repaired once, then nothing left to repair
