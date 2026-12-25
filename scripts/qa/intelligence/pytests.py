"""Run worker unit-test files once and report per property from the JUnit file. No model: the unit conftest blocks the model port."""
import os, pathlib, subprocess, sys, xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[3]
WORKER = ROOT / "agent/python"
PYTHON = os.environ.get("DOCKET_QA_PYTHON") or str(
    WORKER / ".venv/bin/python" if (WORKER / ".venv/bin/python").exists() else sys.executable)


def run(groups: dict[str, list[str]], out: pathlib.Path) -> dict[str, dict]:
    """{group: [test file under tests/unit]} -> {group: {passed, failed, skipped, missing, failures, seconds}}"""
    present = sorted({f for files in groups.values() for f in files if (WORKER / "tests/unit" / f).exists()})
    junit = out / "pytest.xml"
    env = dict(os.environ, PYTHONPATH=f"{WORKER}/src:{ROOT}/scripts/alpha", PYTHONDONTWRITEBYTECODE="1",
               ALPHA_GEN_LOG=str(out / "standin-calls.jsonl"))
    env.pop("ALPHA_GEN_CAP", None)
    junit.unlink(missing_ok=True)
    with open(out / "pytest.log", "wb") as log:
        code = subprocess.run([PYTHON, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "junit_family=xunit1", f"--junitxml={junit}",
                        *[f"tests/unit/{f}" for f in present]], cwd=WORKER, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=1800).returncode
    cases = list(ET.parse(junit).iter("testcase")) if junit.exists() else []
    results = {}
    for group, files in groups.items():
        mine = [c for c in cases if any((c.get("file") or "").endswith("tests/unit/" + f) for f in files)]
        bad = [c for c in mine if c.find("failure") is not None or c.find("error") is not None]
        skipped = sum(c.find("skipped") is not None for c in mine)
        # 0: all passed, 1: some failed. Anything else (collection error, interrupt, crash) means the run is not complete.
        error = None if code in (0, 1) else f"pytest exited {code}; see pytest.log"
        if code == 1 and not any(c.find("failure") is not None or c.find("error") is not None for c in cases):
            error = "pytest exited 1 with no failing case in its report; see pytest.log"
        silent = [f for f in files if f in present and not any(
            (c.get("file") or "").endswith("tests/unit/" + f) for c in mine)]
        results[group] = dict(passed=len(mine) - len(bad) - skipped, failed=len(bad), skipped=skipped,
                              error=error, silent=silent,
                              missing=[f for f in files if f not in present], failures=[f"{c.get('file')}::{c.get('name')}" for c in bad][:10],
                              seconds=round(sum(float(c.get("time") or 0) for c in mine), 2))
    return results


def status(result: dict) -> str:
    if result["failed"] or result.get("error"):
        return "FAIL"
    # A skipped test is a property that was not checked, whatever else in its group passed.
    return "PASS" if result["passed"] and not (result["missing"] or result["skipped"] or result.get("silent")) else "BLOCKED"


def detail(result: dict) -> str:
    text = f"{result['passed']} passed, {result['failed']} failed, {result['skipped']} skipped"
    if result["missing"]:
        text += f"; missing test files: {', '.join(result['missing'])}"
    if result.get("error"):
        text += f"; {result['error']}"
    if result.get("silent"):
        text += f"; no test ran from: {', '.join(result['silent'])}"
    if result["failures"]:
        text += "; " + "; ".join(result["failures"])
    return text
