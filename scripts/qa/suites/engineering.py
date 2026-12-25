#!/usr/bin/env python3
"""qa-engineering: the repository's own tests (Python, Rust, web window, workers). No model can be reached: the model
server address points at a closed port."""
import os, pathlib, re, shutil, subprocess, sys, tempfile, time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from qalib import ROOT, Suite, counts  # noqa: E402

suite = Suite("engineering")
MAIN = pathlib.Path(os.environ.get("DOCKET_QA_RESOURCE_ROOT") or ROOT)
own = MAIN / "agent/python/.venv"
VENV = pathlib.Path(os.environ.get("DOCKET_OCR_VENV") or (own if own.exists() else sys.prefix))
PY = str(VENV / "bin/python")
scratch = pathlib.Path(tempfile.mkdtemp(prefix="qa-eng-"))
home = pathlib.Path.home()
env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKET_", "ALPHA_"))}
env.update(
    HOME=str(scratch), XDG_DATA_HOME=str(scratch / "data"), XDG_CONFIG_HOME=str(scratch / "config"),
    XDG_STATE_HOME=str(scratch / "state"), DOCKET_DATA_DIR=str(scratch / "library"), DOCKET_OCR_VENV=str(VENV),
    CARGO_HOME=os.environ.get("CARGO_HOME") or str(home / ".cargo"), RUSTUP_HOME=os.environ.get("RUSTUP_HOME") or str(home / ".rustup"),
    HF_HOME=os.environ.get("HF_HOME") or str(home / ".cache/huggingface"), HF_HUB_OFFLINE="1",
    PYTHONPATH=f"{ROOT}/agent/python/src:{ROOT}/scripts/alpha",
    OLLAMA_HOST="http://127.0.0.1:9", DOCKET_KERNEL_MODEL_ADDR="127.0.0.1:9",
)
env["ALPHA_GEN_LOG"] = str(suite.dir / "standin-calls.jsonl")  # never the real generation ledger
for key in ("DISPLAY", "WAYLAND_DISPLAY"):
    env.pop(key, None)


def run(case_id, title, command, cwd=ROOT, timeout=3600, needs=(), extra=None, counted=True, excluded=0):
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
    tally, ran, not_run = counts(text, code)
    if code == 0 and counted and not ran:  # exit 0 with nothing executed proves nothing
        suite.case(case_id, title, "BLOCKED", "deterministic", f"exit 0 but no test ran ({tally or 'no count found'})", seconds, [log])
    elif code == 0 and not_run > excluded:  # a check that was required and never performed
        suite.case(case_id, title, "BLOCKED", "deterministic",
                   f"incomplete: {tally}; {not_run - excluded} check(s) not performed beyond the {excluded} declared exclusions",
                   seconds, [log])
    elif code == 0:
        suite.case(case_id, title, "PASS", "deterministic", tally or f"exit 0 ({ran or 'no'} counted tests)", seconds, [log])
    else:
        lines = [l for l in text.splitlines() if re.search(r"FAILED|panicked|^error|Error:|^not ok|\.\.\. FAIL", l)]
        detail = f"exit {code}; {tally}\n" + "\n".join((lines or text.splitlines())[-30:])
        suite.case(case_id, title, "FAIL", "deterministic", detail[-4000:], seconds, [log])
    print(f"  {case_id}: {suite.cases[-1]['status']} {tally} ({seconds} s)", flush=True)


def declared_ignored(*folders):
    """Tests marked `#[ignore]` in these sources: exclusions written down where the test is."""
    return sum(len(re.findall(r"(?m)^\s*#\[ignore\b", path.read_text(errors="replace")))
               for folder in folders for path in (ROOT / folder).rglob("*.rs") if "target" not in path.parts)


cargo = ["cargo", "test", "--offline", "--locked", "--no-fail-fast"]
run("rust-workspace", "Rust workspace tests", [*cargo, "--workspace"], needs=["cargo"],
    excluded=declared_ignored("agent", "desktop/legacy"))
run("python-unit", "Python worker unit tests", [PY, "-m", "pytest", "tests/unit", "-q", "-p", "no:cacheprovider"],
    cwd=ROOT / "agent/python", needs=[PY])
web = ROOT / "frontend"
run("web-unit", "Web window unit tests", ["npm", "test"], cwd=web, needs=["npm", web / "node_modules"])
run("web-types", "Web window type check", ["npx", "--no-install", "tsc", "--noEmit"], cwd=web, needs=["npx", web / "node_modules"], counted=False)
run("tauri-rust", "Web window shell (Tauri) Rust tests", cargo, cwd=ROOT / "desktop" / "tauri", needs=["cargo"],
    excluded=declared_ignored("desktop/tauri"))
run("inference-gate", "Inference gate tests", [sys.executable, "agent/inference/test_gate.py"])
# A pytest module: run as a script it defines its tests, runs none and exits 0.
run("ledger", "Generation ledger tests", [PY, "-m", "pytest", "scripts/alpha/test_ledger.py", "-q", "-p", "no:cacheprovider"], needs=[PY])
# Includes the core profile and release settings on the service built above; a missing prerequisite fails, not skips.
built = pathlib.Path(env.get("CARGO_TARGET_DIR") or ROOT / "target").resolve() / "debug/docketd"
run("qa-harness", "QA gates, core profile and release settings", [sys.executable, "-m", "unittest", "discover", "-s", "scripts/qa/tests"],
    extra={"DOCKET_QA_DOCKETD": str(built), "DOCKET_QA_REQUIRE": "1"})
shutil.rmtree(scratch, ignore_errors=True)
suite.finish()
