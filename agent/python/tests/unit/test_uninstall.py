"""`docket-uninstall` against a made-up installation in a scratch folder, with a stand-in keyring helper."""

import os
import shutil
import subprocess
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[4] / "packaging" / "uninstall.sh"


def _run(tmp_path: Path, *args: str) -> list[str]:
    prefix, home = tmp_path / "prefix", tmp_path / "home"
    data = home / "library"
    for folder in (prefix / "venv", prefix / "bin", data / "kernel"):
        folder.mkdir(parents=True, exist_ok=True)
    (prefix / "MANIFEST.json").write_text("{}")
    (prefix / "venv" / "pyvenv.cfg").write_text("")
    calls = tmp_path / "keyring-calls"
    for name, body in (("docketd", ""), ("docket-record-key", f'echo "$*" >> {calls}\n')):
        (prefix / "bin" / name).write_text(f"#!/bin/sh\n{body}")
        (prefix / "bin" / name).chmod(0o755)
    env = {"PATH": os.environ["PATH"], "HOME": str(home), "DOCKET_DATA_DIR": str(data)}
    subprocess.run([shutil.which("bash"), str(SCRIPT), "--prefix", str(prefix), *args], env=env, check=True)
    return calls.read_text().splitlines() if calls.exists() else []


def test_removing_data_deletes_the_saved_gmail_sign_in(tmp_path):
    calls = _run(tmp_path, "--remove-data", "--confirm-delete-my-data")
    assert calls == [f"--gmail delete {tmp_path / 'home' / 'library' / 'kernel'}"]


def test_the_sign_in_is_kept_with_the_data(tmp_path):
    assert _run(tmp_path) == []
    assert _run(tmp_path, "--remove-data", "--confirm-delete-my-data", "--dry-run") == []
