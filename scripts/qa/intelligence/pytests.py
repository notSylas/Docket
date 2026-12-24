"""Run worker unit-test files once and report per property from the JUnit file. No model: the unit conftest blocks the model port."""
import os, pathlib, subprocess, xml.etree.ElementTree as ET

ROOT = pathlib.Path(__file__).resolve().parents[3]
WORKER = ROOT / "services/document-worker"
PYTHON = os.environ.get("DOCKET_QA_PYTHON") or "/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Docket/services/document-worker/.venv/bin/python"


def run(groups: dict[str, list[str]], out: pathlib.Path) -> dict[str, dict]:
    """{group: [test file under tests/unit]} -> {group: {passed, failed, skipped, missing, failures, seconds}}"""
    present = sorted({f for files in groups.values() for f in files if (WORKER / "tests/unit" / f).exists()})
    junit = out / "pytest.xml"
    env = dict(os.environ, PYTHONPATH=f"{WORKER}/src:{ROOT}/tooling/alpha", PYTHONDONTWRITEBYTECODE="1",
               ALPHA_GEN_LOG=str(out / "standin-calls.jsonl"))
    env.pop("ALPHA_GEN_CAP", None)
    junit.unlink(missing_ok=True)
    with open(out / "pytest.log", "wb") as log:
        subprocess.run([PYTHON, "-m", "pytest", "-q", "-p", "no:cacheprovider", "-o", "junit_family=xunit1", f"--junitxml={junit}",
                        *[f"tests/unit/{f}" for f in present]], cwd=WORKER, env=env, stdout=log, stderr=subprocess.STDOUT, timeout=1800)
    cases = list(ET.parse(junit).iter("testcase")) if junit.exists() else []
    results = {}
    for group, files in groups.items():
        mine = [c for c in cases if any((c.get("file") or "").endswith("tests/unit/" + f) for f in files)]
        bad = [c for c in mine if c.find("failure") is not None or c.find("error") is not None]
        skipped = sum(c.find("skipped") is not None for c in mine)
        results[group] = dict(passed=len(mine) - len(bad) - skipped, failed=len(bad), skipped=skipped,
                              missing=[f for f in files if f not in present], failures=[f"{c.get('file')}::{c.get('name')}" for c in bad][:10],
                              seconds=round(sum(float(c.get("time") or 0) for c in mine), 2))
    return results


def status(result: dict) -> str:
    if result["failed"]:
        return "FAIL"
    # A skipped test is a property that was not checked, whatever else in its group passed.
    return "PASS" if result["passed"] and not result["missing"] and not result["skipped"] else "BLOCKED"


def detail(result: dict) -> str:
    text = f"{result['passed']} passed, {result['failed']} failed, {result['skipped']} skipped"
    if result["missing"]:
        text += f"; missing test files: {', '.join(result['missing'])}"
    if result["failures"]:
        text += "; " + "; ".join(result["failures"])
    return text
