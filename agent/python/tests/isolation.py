"""The development binaries and the runtime environment tests use. A test never finds a program on PATH, never runs the installed
application and never sees the person's library.

Why: a test once picked an old `docketd` left in `target/release`, which ignored its subcommand and started as the daemon with the
defaults, running the installed `docket worker`."""

from __future__ import annotations

import os
import stat
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
# A build that has both knows the `execute` subcommand and refuses an unisolated environment. An older one is never started.
_MARKERS = (b"docketd execute", b"DOCKET_ISOLATED")
_BLOCKER = "#!/bin/sh\necho 'blocked: tests do not run the program on PATH' >&2\nexit 97\n"


def development_docketd() -> Path | None:
    """`DOCKET_TEST_DOCKETD`, else this checkout's own build (debug first). None when there is no usable one."""
    explicit = os.environ.get("DOCKET_TEST_DOCKETD")
    candidates = [Path(explicit)] if explicit else [ROOT / "target/debug/docketd", ROOT / "target/release/docketd"]
    for path in candidates:
        if path.is_file() and all(marker in path.read_bytes() for marker in _MARKERS):
            return path
    return None


def isolate() -> Path:
    """Point this process and everything it starts at a scratch runtime. Returns the scratch folder."""
    scratch = Path(tempfile.mkdtemp(prefix="docket-tests-run-"))
    (scratch / "runtime").mkdir(mode=0o700)
    blocked = scratch / "blocked"
    blocked.mkdir()
    for name in ("docket", "docketd", "docket-app"):
        (blocked / name).write_text(_BLOCKER)
        (blocked / name).chmod(stat.S_IRWXU)
    for name in ("DOCKETD_BIN", "DOCKET_RUST_EXECUTION_BIN"):
        os.environ.pop(name, None)
    os.environ.update({
        "DOCKET_ISOLATED": "1",
        "DOCKET_DATA_DIR": str(scratch / "data"),
        "DOCKET_SOCKET": str(scratch / "runtime" / "docketd.sock"),
        "XDG_RUNTIME_DIR": str(scratch / "runtime"),
        "XDG_CONFIG_HOME": str(scratch / "config"),
        "DOCKET_WORKER_CMD": "/bin/false",
        "DOCKET_IMPORT_CMD": "/bin/false",
        "PATH": f"{blocked}{os.pathsep}{os.environ.get('PATH', os.defpath)}",
    })
    if sys.platform in ("win32", "darwin"):
        # Settings and the library are found under the home folder there, not through XDG variables.
        home = scratch / "home"
        home.mkdir()
        os.environ.update({"HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home / "AppData" / "Local")})
    return scratch
