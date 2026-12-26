"""`docketd library-backup|library-restore` against `operations/backup.py`, on scratch libraries only.

Needs a development build of docketd (`DOCKET_TEST_DOCKETD`, else this checkout's target folder)."""

import json
import os
import shutil
import sqlite3
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from docket.core.writer_lock import LOCK_FILENAME, WriterLock
from docket.inference.providers.gateway import FakeInferenceGateway
from docket.interfaces.cli.context import AppContext
from docket.operations import backup as snapshots
from tests.isolation import development_docketd

BINARY = development_docketd()
pytestmark = pytest.mark.skipif(
    BINARY is None or b"docketd library-backup" not in BINARY.read_bytes(), reason="no docketd with library-backup")


def rust(command, data, *args, ok=True):
    run = subprocess.run([str(BINARY), command, "--data", str(data), *map(str, args)],
                         capture_output=True, text=True, timeout=120)
    assert (run.returncode == 0) == ok, run.stdout + run.stderr
    return run.stdout if ok else run.stderr.strip()


@pytest.fixture
def library(tmp_path):
    root = tmp_path / "library é"
    context = AppContext.for_testing(
        data_dir=root, gateway=FakeInferenceGateway(), parser=SimpleNamespace(parser_name="unused", parser_version="1"))
    for folder, name in ((root / "imports" / "batch", "reserve.txt"), (tmp_path / "documents", "note.md")):
        folder.mkdir(parents=True)
        (folder / name).write_text(f"The approved reserve in {name} is 420 rupees.\n")
        source = context.source_manager.register_source(folder)
        context.pipeline.run_ingestion_for_source(source.id)
    context.engine.dispose()
    records = {
        "preferences.json": '{"consent": true}', "feedback/feedback.jsonl": "{}\n",
        "connectors/gmail/one.eml": "Subject: x\n\nbody\n", ".kernel/records/conversations/c.json": "{}",
        ".kernel/records/memory/records/m.json": "{}", ".kernel/records/work/a/w.json": "{}",
        "kernel/schedule/jobs/j.json": "{}", "kernel/vault.check": "sealed",
        ".kernel/records/web/cookies": "session", ".kernel/records/profile-1/p": "session",
        ".kernel/records/conversations/half.tmp": "x", ".kernel/docketd.log": "log", "logs/docket.log": "log",
    }
    for name, text in records.items():
        (root / name).parent.mkdir(parents=True, exist_ok=True)
        (root / name).write_text(text)
    return root


def tree(root: Path) -> dict:
    """Every file and its bytes; the database by its content, the lock by its presence."""
    found = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if not path.is_file() or name.startswith("docket.sqlite3-"):
            continue
        if name == "docket.sqlite3":
            with sqlite3.connect(path) as db:
                found[name] = "\n".join(db.iterdump())
        else:
            found[name] = (path.read_bytes(), path.stat().st_mode & 0o077 == 0 if name.startswith("imports") else None)
    return found


def manifest(snapshot: Path) -> dict:
    return json.loads((snapshot / "backup.json").read_text())


def test_both_make_the_same_snapshot(library, tmp_path):
    ours, theirs = tmp_path / "rust", tmp_path / "python"
    output = rust("library-backup", library, ours)
    snapshots.backup(library, theirs)
    assert snapshots.describe_backup(theirs) in output
    a, b = manifest(ours), manifest(theirs)
    for key in ("format_version", "docket_version", "migration_revision", "index_manifest", "data_dir"):
        assert a[key] == b[key], key
    assert set(a) == set(b) and set(a["files"]) == set(b["files"])
    for name in a["files"]:
        if name != "docket.sqlite3":
            assert a["files"][name] == b["files"][name], name
    left, right = tree(ours), tree(theirs)
    left.pop("backup.json"), right.pop("backup.json")
    assert left == right
    assert not any("web" in n or "profile-" in n or n.endswith((".tmp", ".log")) for n in a["files"])
    assert ours.stat().st_mode & 0o077 == 0


@pytest.mark.parametrize("maker", ["rust", "python"])
def test_a_snapshot_restores_the_same_with_either(library, tmp_path, maker):
    snapshot = tmp_path / "snapshot"
    if maker == "rust":
        rust("library-backup", library, snapshot)
    else:
        snapshots.backup(library, snapshot)
    # Both restore into the same path (one after the other), so the rebased records can be compared.
    target = tmp_path / "moved"
    rust("library-restore", target, snapshot)
    by_rust = tree(target)
    shutil.rmtree(target)
    snapshots.restore(target, snapshot)
    assert by_rust == tree(target)
    assert f"{target}/imports/batch" in by_rust["docket.sqlite3"]


def test_forced_restore_keeps_and_carries_the_same(library, tmp_path):
    snapshot = tmp_path / "snapshot"
    rust("library-backup", library, snapshot)
    (library / "preferences.json").write_text('{"consent": false}')
    (library / "new-since" / "x").parent.mkdir()
    (library / "new-since" / "x").write_text("kept")
    os.utime(library / "new-since" / "x", (1_000_000, 1_000_000))
    copy = tmp_path / "copy"
    shutil.copytree(library, copy)

    assert "not empty" in rust("library-restore", library, snapshot, ok=False)
    output = rust("library-restore", library, snapshot, "--force")
    kept: list[str] = []
    snapshots.restore(copy, snapshot, force=True, kept=kept)
    assert f"Carried over because the backup does not have it: {', '.join(kept)}." in output
    after = tree(library)
    assert after["preferences.json"][0] == b'{"consent": true}' and after["new-since/x"][0] == b"kept"
    assert (library / "new-since" / "x").stat().st_mtime == 1_000_000
    previous = next(tmp_path.glob(f"{library.name}.previous-*"))
    assert (previous / "preferences.json").read_text() == '{"consent": false}'
    assert (library / LOCK_FILENAME).stat().st_ino == (previous / LOCK_FILENAME).stat().st_ino


def _refusal(data, snapshot, force=False) -> str:
    with pytest.raises(snapshots.BackupError) as error:
        snapshots.restore(data, snapshot, force=force)
    return str(error.value)


@pytest.mark.parametrize("damage", ["changed", "extra", "missing", "link", "path", "revision"])
def test_a_damaged_snapshot_is_refused_by_both_and_nothing_is_replaced(library, tmp_path, damage):
    snapshot = tmp_path / "snapshot"
    rust("library-backup", library, snapshot)
    record = manifest(snapshot)
    if damage == "changed":
        (snapshot / "preferences.json").write_text('{"consent": null}')
    elif damage == "extra":
        (snapshot / "imports" / "unlisted").write_text("x")
    elif damage == "missing":
        (snapshot / "preferences.json").unlink()
    elif damage == "link":
        (snapshot / "preferences.json").unlink()
        (snapshot / "preferences.json").symlink_to("/etc/hostname")
    elif damage == "path":
        record["files"]["../outside"] = record["files"].pop("preferences.json")
        (snapshot / "preferences.json").rename(tmp_path / "outside")
    else:
        record["migration_revision"] = "0000"
    if damage in ("path", "revision"):
        (snapshot / "backup.json").write_text(json.dumps(record))
    target = tmp_path / "target"
    assert rust("library-restore", target, snapshot, ok=False) == _refusal(target, snapshot)
    assert [p.name for p in target.iterdir()] == [LOCK_FILENAME]
    assert not list(tmp_path.glob("target.previous-*"))


def test_backup_refusals(library, tmp_path):
    assert "outside the library" in rust("library-backup", library, library / "inside", ok=False)
    assert "already exists" in rust("library-backup", library, tmp_path, ok=False)
    assert "Python" in rust("library-backup", library, tmp_path / "a.zip", ok=False)
    with WriterLock(library).hold("indexing temporary fixtures"):
        assert "doing indexing temporary fixtures" in rust("library-backup", library, tmp_path / "busy", ok=False)
    link = library / "imports" / "link"
    link.symlink_to("/etc/hostname")
    assert "symbolic link" in rust("library-backup", library, tmp_path / "linked", ok=False)
    link.unlink()
    original = next(p for p in (library / "evidence_store" / "objects").rglob("*") if p.is_file())
    original.chmod(0o600)
    original.write_bytes(b"tampered")
    assert "damaged" in rust("library-backup", library, tmp_path / "tampered", ok=False)
    index = library / "index_manifest.json"
    assert not (tmp_path / "tampered").exists() and not list(tmp_path.glob(".docket-backup-*"))
    assert index.exists()


def test_vectors_must_match_the_index_manifest(library, tmp_path):
    index = library / "index_manifest.json"
    record = json.loads(index.read_text())
    record["embed_dimension"] += 1
    index.write_text(json.dumps(record))
    with pytest.raises(snapshots.BackupError) as error:
        snapshots.backup(library, tmp_path / "python")
    assert rust("library-backup", library, tmp_path / "rust", ok=False) == str(error.value)


def test_restore_refuses_while_a_service_uses_the_library(library, tmp_path):
    snapshot = tmp_path / "snapshot"
    rust("library-backup", library, snapshot)
    # A process that only looks like the service to /proc.
    service = subprocess.Popen(["docketd", "30"], executable="/bin/sleep", env={"DOCKET_DATA_DIR": str(library)})
    try:
        message = rust("library-restore", library, snapshot, "--force", ok=False)
        assert f"process {service.pid}" in message and message == _refusal(library, snapshot, force=True)
    finally:
        service.kill()
        service.wait()


def test_a_row_still_in_the_write_ahead_log_is_in_the_snapshot(library, tmp_path):
    live = sqlite3.connect(library / "docket.sqlite3")
    live.execute("PRAGMA journal_mode=WAL")
    live.execute("CREATE TABLE probe (value TEXT)")
    live.execute("INSERT INTO probe VALUES ('still in the log')")
    live.commit()
    rust("library-backup", library, tmp_path / "snapshot")
    live.close()
    with sqlite3.connect(tmp_path / "snapshot" / "docket.sqlite3") as db:
        assert db.execute("SELECT value FROM probe").fetchone()[0] == "still in the log"


def test_incremental_backup_links_unchanged_originals(library, tmp_path):
    first, second = tmp_path / "first", tmp_path / "second"
    rust("library-backup", library, first)
    rust("library-backup", library, second, "--incremental-from", first)
    originals = [p for p in (second / "evidence_store" / "objects").rglob("*") if p.is_file()]
    assert originals and all(p.stat().st_nlink > 1 for p in originals)
