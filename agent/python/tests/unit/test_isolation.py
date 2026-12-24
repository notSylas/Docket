"""Tests start only development builds against scratch folders (the worker-launch incident: see `tests/isolation.py`)."""

from __future__ import annotations

import json
import os
import shutil
import stat
import subprocess
from decimal import Decimal
from pathlib import Path

import pytest

from docket.core.config import settings
from docket.intelligence.tables import executor
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.units import Unit
from tests import isolation


def _script(path: Path, body: str) -> Path:
    path.write_text("#!/bin/sh\n" + body)
    path.chmod(stat.S_IRWXU)
    return path


def test_a_binary_from_before_the_guard_is_never_chosen(tmp_path, monkeypatch):
    old = _script(tmp_path / "docketd", "exec sleep 60\n")
    monkeypatch.setenv("DOCKET_TEST_DOCKETD", str(old))
    assert isolation.development_docketd() is None
    with_execute_only = _script(tmp_path / "docketd", "# docketd execute\nexec sleep 60\n")
    monkeypatch.setenv("DOCKET_TEST_DOCKETD", str(with_execute_only))
    assert isolation.development_docketd() is None


def test_an_old_daemon_given_to_the_executor_cannot_reach_a_worker_socket_or_library(tmp_path, monkeypatch):
    """The incident itself: a `docketd` that ignores `execute` starts as the daemon. It must find nothing to use."""
    seen = tmp_path / "seen"
    old = _script(tmp_path / "docketd", f'printf "%s\\n" "$DOCKET_SOCKET" "$DOCKET_DATA_DIR" "$DOCKET_WORKER_CMD" "$DOCKET_IMPORT_CMD" > {seen}\n')
    monkeypatch.setattr(settings, "rust_execution", "rust")
    monkeypatch.setattr(settings, "rust_execution_bin", str(old))
    operands = [executor.operand("a", Decimal(1), Unit(), version_id="v")]
    with pytest.raises(Refusal):
        executor.run("sum", lambda: executor.Computed(value="1"), lambda: (operands, {"authorized_versions": ["v"]}))
    executor._process.close()  # noqa: SLF001
    assert seen.read_text().split() == ["/dev/null/docket-exec", "/dev/null/docket-exec", "/bin/false", "/bin/false"]


def test_programs_named_on_path_are_blocked_and_the_runtime_is_scratch():
    assert os.environ["DOCKET_ISOLATED"] == "1"
    real = Path.home() / ".local"
    for name in ("DOCKET_DATA_DIR", "DOCKET_SOCKET", "XDG_RUNTIME_DIR"):
        assert not Path(os.environ[name]).is_relative_to(real) and not os.environ[name].startswith("/run/user")
    for program in ("docket", "docketd", "docket-app"):
        found = shutil.which(program)
        assert found is not None and subprocess.run([found], capture_output=True).returncode == 97


@pytest.mark.skipif(isolation.development_docketd() is None, reason="docketd is not built (cargo build -p docketd)")
@pytest.mark.parametrize("missing", ["DOCKET_DATA_DIR", "DOCKET_SOCKET", "DOCKET_WORKER_CMD"])
def test_the_daemon_refuses_to_start_on_a_default(tmp_path, missing):
    env = {"HOME": str(tmp_path), "DOCKET_ISOLATED": "1", "DOCKET_DATA_DIR": str(tmp_path / "data"),
           "DOCKET_SOCKET": str(tmp_path / "d.sock"), "DOCKET_WORKER_CMD": "/bin/false"}
    del env[missing]
    done = subprocess.run([str(isolation.development_docketd())], env=env, capture_output=True, text=True, timeout=30)
    assert done.returncode != 0 and f"{missing} is not set" in done.stderr + done.stdout
    assert not (tmp_path / "d.sock").exists()
