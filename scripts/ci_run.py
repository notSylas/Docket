#!/usr/bin/env python3
"""Runs the checks of scripts/ci_checks.json: `ci_run.py [LANE ...]` (no lane: all of them). Every check is run, a missing
tool is a failure rather than a skip, and the exit status is non-zero if any of them failed."""
import json, os, pathlib, shlex, shutil, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
CHECKS = json.loads((ROOT / "scripts/ci_checks.json").read_text())["checks"]


def main(lanes: list[str], checks=CHECKS, root=ROOT) -> int:
    known = sorted({c["lane"] for c in checks})
    if unknown := [name for name in lanes if name not in known]:
        print(f"unknown lane {', '.join(unknown)}; lanes: {', '.join(known)}", file=sys.stderr)
        return 2
    target = pathlib.Path(os.environ.get("CARGO_TARGET_DIR") or root / "target")
    python = os.environ.get("DOCKET_CI_PYTHON") or sys.executable
    failed = []
    for check in checks:
        if lanes and check["lane"] not in lanes:
            continue
        command = shlex.split(check["command"])
        command[0] = python if command[0] == "python" else command[0]
        # the release lane tests the service it has just built
        env = dict(os.environ, DOCKET_QA_DOCKETD=str(target / "debug/docketd"), **check.get("env", {}))
        print(f"== [{check['lane']}] {check['command']}", flush=True)
        if not shutil.which(command[0]):
            failed.append(f"{check['command']} ({command[0]} not found)")
        elif subprocess.run(command, cwd=root / check.get("cwd", "."), env=env).returncode:
            failed.append(check["command"])
    print("\n".join(["FAILED:", *failed]) if failed else "all checks passed")
    print("not covered by these checks: see the NOT COVERED lines of .github/workflows/ci.yml")
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
