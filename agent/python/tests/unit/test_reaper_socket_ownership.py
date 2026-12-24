"""The launcher's reaper removes only its own dead endpoint. Scratch paths and owned `sleep` processes only."""
import importlib.util
import os
import socket
import subprocess
import sys
from pathlib import Path

import pytest

REAPER = Path(__file__).resolve().parents[4] / "packaging" / "launcher" / "docket-reaper.py"


def bind(path):
    s = socket.socket(socket.AF_UNIX)
    s.bind(str(path))
    s.listen(1)
    return s


def run_reaper(monkeypatch, tmp_path, at_service_death):
    """The reaper watches two owned processes; `at_service_death` runs in place of its wait, after it has seen the socket."""
    spec = importlib.util.spec_from_file_location("reaper", REAPER)
    reaper = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(reaper)
    launcher = subprocess.Popen(["sleep", "30"])
    service = subprocess.Popen(["sleep", "30"], start_new_session=True)
    path = tmp_path / "d.sock"
    old = bind(path)

    def sleep(_seconds):
        if service.poll() is None:
            service.kill()
            service.wait()
            old.close()
            at_service_death(path)

    monkeypatch.setattr(reaper.time, "sleep", sleep)
    monkeypatch.setattr(sys, "argv", ["reaper", "--launcher", str(launcher.pid), "--service", str(service.pid), "--socket", str(path)])
    try:
        assert reaper.main() == 0
    finally:
        launcher.kill()
        launcher.wait()
    return path


def test_its_own_dead_socket_is_removed(monkeypatch, tmp_path):
    assert not run_reaper(monkeypatch, tmp_path, lambda path: None).exists()


@pytest.mark.parametrize("live", [True, False])
def test_a_replacement_endpoint_survives(monkeypatch, tmp_path, live):
    held = []

    def replace(path):
        os.unlink(path)
        held.append(bind(path))
        if not live:  # bound by the next service but not yet listening long enough to matter: the file identity differs
            held[0].close()

    path = run_reaper(monkeypatch, tmp_path, replace)
    assert path.exists()
    held[0].close()
