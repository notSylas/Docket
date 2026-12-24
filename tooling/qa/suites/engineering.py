#!/usr/bin/env python3
"""qa-engineering: the repository's own tests (Python, Rust, web window, workers). No model can be reached: the model
server address points at a closed port."""
import os, pathlib, re, shutil, subprocess, sys, tempfile, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from qalib import ROOT, Suite  # noqa: E402

suite = Suite("engineering")
MAIN = pathlib.Path(os.environ.get("DOCKET_QA_RESOURCE_ROOT") or "/home/pc/Desktop/Rajdeep_Dev/Local_Agent/Docket")
VENV = pathlib.Path(os.environ.get("DOCKET_OCR_VENV") or MAIN / "services/document-worker/.venv")
PY = str(VENV / "bin/python")
scratch = pathlib.Path(tempfile.mkdtemp(prefix="qa-eng-"))
home = pathlib.Path.home()
env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKET_", "ALPHA_"))}
env.update(
    HOME=str(scratch), XDG_DATA_HOME=str(scratch / "data"), XDG_CONFIG_HOME=str(scratch / "config"),
    XDG_STATE_HOME=str(scratch / "state"), DOCKET_DATA_DIR=str(scratch / "library"), DOCKET_OCR_VENV=str(VENV),
    CARGO_HOME=os.environ.get("CARGO_HOME") or str(home / ".cargo"), RUSTUP_HOME=os.environ.get("RUSTUP_HOME") or str(home / ".rustup"),
    HF_HOME=os.environ.get("HF_HOME") or str(home / ".cache/huggingface"), HF_HUB_OFFLINE="1",
    PYTHONPATH=f"{ROOT}/services/document-worker/src:{ROOT}/tooling/alpha",
    OLLAMA_HOST="http://127.0.0.1:9", DOCKET_KERNEL_MODEL_ADDR="127.0.0.1:9",
)
env["ALPHA_GEN_LOG"] = str(suite.dir / "standin-calls.jsonl")  # never the real generation ledger
for key in ("DISPLAY", "WAYLAND_DISPLAY"):
    env.pop(key, None)


def run(case_id, title, command, cwd=ROOT, timeout=3600, needs=(), extra=None, counted=True):
    """One test command as one case: PASS on exit 0; the detail carries the tool's own counts when it prints any."""
    missing = [str(n) for n in needs if not pathlib.Path(n).exists() and not shutil.which(str(n))]
    if missing:
        suite.case(case_id, title, "BLOCKED", "deterministic", "missing: " + ", ".join(missing))
        return
    log = suite.dir / f"{case_id}.log"
    start = time.time()
    with open(log, "wb") as out:
        try:
            code = subprocess.run(command, cwd=cwd, env=dict(env, **(extra or {})), stdout=out, stderr=subprocess.STDOUT,
                                  timeout=timeout).returncode
        except subprocess.TimeoutExpired:
            code = "timeout"
    seconds = round(time.time() - start, 1)
    text = log.read_text(errors="replace")
    rust = re.findall(r"test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored", text)
    if rust:
        tally = "{} passed, {} failed, {} ignored".format(*(sum(int(r[i]) for r in rust) for i in range(3)))
        ran = sum(int(r[0]) for r in rust)
    elif node := re.search(r"(?m)^\S+ pass (\d+)\n\S+ fail (\d+)", text):
        tally, ran = f"{node[1]} passed, {node[2]} failed", int(node[1])
    elif unit := re.search(r"(?m)^Ran (\d+) tests? in", text):
        skipped = re.search(r"(?m)^OK \(skipped=(\d+)", text)
        ran = int(unit[1]) - (int(skipped[1]) if skipped else 0)
        tally = f"{ran} passed" + (f", {skipped[1]} skipped" if skipped else "") if code == 0 else f"{unit[1]} ran"
    else:
        found = re.findall(r"(\d+) (passed|failed|skipped|errors?)\b", "\n".join(text.splitlines()[-40:]))
        tally = ", ".join(f"{n} {w}" for n, w in found)
        ran = sum(int(n) for n, w in found if w == "passed") or len(re.findall(r"(?m)^(?:ok\b|PASS\b)", text))
    if code == 0 and counted and not ran:  # exit 0 with nothing executed proves nothing
        suite.case(case_id, title, "BLOCKED", "deterministic", f"exit 0 but no test ran ({tally or 'no count found'})", seconds, [log])
    elif code == 0:
        suite.case(case_id, title, "PASS", "deterministic", tally or f"exit 0 ({ran or 'no'} counted tests)", seconds, [log])
    else:
        lines = [l for l in text.splitlines() if re.search(r"FAILED|panicked|^error|Error:|^not ok|\.\.\. FAIL", l)]
        detail = f"exit {code}; {tally}\n" + "\n".join((lines or text.splitlines())[-30:])
        suite.case(case_id, title, "FAIL", "deterministic", detail[-4000:], seconds, [log])
    print(f"  {case_id}: {suite.cases[-1]['status']} {tally} ({seconds} s)", flush=True)


cargo = ["cargo", "test", "--offline", "--locked", "--no-fail-fast"]
run("rust-workspace", "Rust workspace tests", [*cargo, "--workspace"], needs=["cargo"])
run("python-unit", "Python worker unit tests", [PY, "-m", "pytest", "tests/unit", "-q", "-p", "no:cacheprovider"],
    cwd=ROOT / "services/document-worker", needs=[PY])
web = ROOT / "apps/desktop"
run("web-unit", "Web window unit tests", ["npm", "test"], cwd=web, needs=["npm", web / "node_modules"])
run("web-types", "Web window type check", ["npx", "--no-install", "tsc", "--noEmit"], cwd=web, needs=["npx", web / "node_modules"], counted=False)
run("tauri-rust", "Web window shell (Tauri) Rust tests", cargo, cwd=web / "src-tauri", needs=["cargo"])
run("inference-gate", "Inference gate tests", [sys.executable, "services/inference/test_gate.py"])
# A pytest module: run as a script it defines its tests, runs none and exits 0.
run("ledger", "Generation ledger tests", [PY, "-m", "pytest", "tooling/alpha/test_ledger.py", "-q", "-p", "no:cacheprovider"], needs=[PY])
# Includes the core profile and release settings on the service built above; a missing prerequisite fails, not skips.
built = pathlib.Path(env.get("CARGO_TARGET_DIR") or ROOT / "target").resolve() / "debug/docketd"
run("qa-harness", "QA gates, core profile and release settings", [sys.executable, "-m", "unittest", "discover", "-s", "tooling/qa/tests"],
    extra={"DOCKET_QA_DOCKETD": str(built), "DOCKET_QA_REQUIRE": "1"})
shutil.rmtree(scratch, ignore_errors=True)
suite.finish()
