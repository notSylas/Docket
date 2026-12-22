"""tooling/launch/make-venv.sh: argument handling, refusals (it must never touch the historical environment), and a real build of
an empty-lock environment from an empty local wheelhouse (no network, no package downloaded)."""
from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[4]
SCRIPT = ROOT / "tooling" / "launch" / "make-venv.sh"
pytestmark = pytest.mark.skipif(not SCRIPT.is_file() or not Path("/usr/bin/python3.12").exists(), reason="script or python3.12 missing")


def run(*args: str, env: dict | None = None):
    e = {**os.environ, **(env or {})}
    return subprocess.run(["bash", str(SCRIPT), *args], capture_output=True, text=True, env=e, timeout=120)


@pytest.fixture
def lock(tmp_path):
    f = tmp_path / "lock.txt"
    f.write_text("# no packages\n")
    (tmp_path / "wh").mkdir()
    return f


def test_no_wheelhouse_and_no_network_flag_is_refused(tmp_path):
    r = run("--dry-run", "--dest", str(tmp_path / "v"))
    assert r.returncode == 2 and "--wheelhouse" in r.stderr and not (tmp_path / "v").exists()


def test_unknown_argument_missing_lock_and_missing_wheelhouse(tmp_path, lock):
    assert run("--bogus").returncode == 2
    assert "lock file not found" in run("--lock", str(tmp_path / "none"), "--allow-network").stderr
    assert "wheelhouse not found" in run("--lock", str(lock), "--wheelhouse", str(tmp_path / "none")).stderr


def test_dry_run_creates_nothing_and_reports_coverage(tmp_path, lock):
    dest = tmp_path / "v"
    r = run("--dry-run", "--lock", str(lock), "--wheelhouse", str(tmp_path / "wh"), "--dest", str(dest))
    assert r.returncode == 0 and "dry run: nothing created" in r.stdout and "0 of 0 pins" in r.stdout and not dest.exists()
    (tmp_path / "pins.txt").write_text("alpha==1.0\nbeta==2.0\n")
    (tmp_path / "wh" / "alpha-1.0-py3-none-any.whl").write_bytes(b"")
    r = run("--dry-run", "--lock", str(tmp_path / "pins.txt"), "--wheelhouse", str(tmp_path / "wh"), "--dest", str(dest))
    assert r.returncode == 0 and "1 of 2 pins" in r.stdout and "WARNING" in r.stdout
    assert run("--lock", str(tmp_path / "pins.txt"), "--wheelhouse", str(tmp_path / "wh"), "--dest", str(dest)).returncode == 2
    assert not dest.exists()


def test_unpinned_lock_line_is_refused(tmp_path):
    (tmp_path / "wh").mkdir()
    (tmp_path / "bad.txt").write_text("requests>=2\n")
    r = run("--dry-run", "--lock", str(tmp_path / "bad.txt"), "--wheelhouse", str(tmp_path / "wh"), "--dest", str(tmp_path / "v"))
    assert r.returncode == 2 and "exact pin" in r.stderr


def test_existing_link_and_historical_locations_are_refused(tmp_path, lock):
    wh = str(tmp_path / "wh")
    existing = tmp_path / "exists"
    existing.mkdir()
    assert "already exists" in run("--dry-run", "--lock", str(lock), "--wheelhouse", wh, "--dest", str(existing)).stderr
    link = tmp_path / "link"
    link.symlink_to(existing)
    assert "is a link" in run("--dry-run", "--lock", str(lock), "--wheelhouse", wh, "--dest", str(link)).stderr
    # inside the historical resource folder
    root = tmp_path / "Local_Agent"
    (root / "backend").mkdir(parents=True)
    r = run("--dry-run", "--lock", str(lock), "--wheelhouse", wh, "--dest", str(root / "backend" / "newenv"),
            env={"DOCKET_RESOURCE_ROOT": str(root)})
    assert r.returncode == 2 and "historical resource folder" in r.stderr
    # the checkout's own linked environments (when present here) can be neither the destination nor inside or around it
    for name in (".venv", ".venv-worker"):
        linked = ROOT / "services" / "document-worker" / name
        if linked.exists():
            inside = run("--dry-run", "--lock", str(lock), "--wheelhouse", wh, "--dest", str(linked.resolve() / "inner"))
            assert inside.returncode == 2
            assert run("--dry-run", "--lock", str(lock), "--wheelhouse", wh, "--dest", str(linked)).returncode == 2


def test_builds_an_isolated_environment_from_an_empty_lock_without_network(tmp_path, lock):
    dest = tmp_path / "venv"
    r = run("--lock", str(lock), "--wheelhouse", str(tmp_path / "wh"), "--dest", str(dest))
    assert r.returncode == 0, r.stderr
    cfg = (dest / "pyvenv.cfg").read_text()
    assert "include-system-site-packages = false" in cfg
    probe = subprocess.run([str(dest / "bin" / "python"), "-c",
                            "import sys, docket, ledger; print(sys.prefix); print(docket.__file__); print(ledger.__file__)"],
                           capture_output=True, text=True, env={"PATH": "/usr/bin:/bin"})
    prefix, package, led = probe.stdout.split()
    assert Path(prefix) == dest
    assert Path(package) == ROOT / "services" / "document-worker" / "src" / "docket" / "__init__.py"
    assert Path(led) == ROOT / "tooling" / "alpha" / "ledger.py"        # this checkout's, never another one's
    # and the coupling report is clean for it
    from docket.core import portability
    found = portability.couplings(ROOT, prefix=dest, package_file=package, site_dirs=[next(dest.glob("lib/python3*/site-packages"))])
    assert [f for f in found if f["level"] == "warning"] == []
    # a second run never reuses it
    assert run("--lock", str(lock), "--wheelhouse", str(tmp_path / "wh"), "--dest", str(dest)).returncode == 2


def test_no_ledger_hook_option(tmp_path, lock):
    dest = tmp_path / "venv"
    assert run("--lock", str(lock), "--wheelhouse", str(tmp_path / "wh"), "--dest", str(dest), "--no-ledger-hook").returncode == 0
    assert not list(dest.glob("lib/python3*/site-packages/docket_inference_ledger.pth"))
