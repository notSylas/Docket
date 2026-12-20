"""The real window on the real daemon, document worker and approval channel; only the model is scripted (nothing is
generated). usage: e2e.py main|layout WIDTHxHEIGHT OUTDIR     Needs the test build: see build-shots.sh."""
import json, os, pathlib, subprocess, sys, time

os.environ["MODE"] = "scripted"
os.environ.setdefault("M11_SCRATCH", "/tmp/claude-1000/renaissance-e2e")
HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
sys.path.insert(0, str(REPO / "research/m11-ascension"))
import run
from run import m91

step, size, out = sys.argv[1], sys.argv[2], pathlib.Path(sys.argv[3]).resolve()
out.mkdir(parents=True, exist_ok=True)
data = run.SCRATCH / f"window-{step}"
binary = REPO / "app/kivon-ui/src-tauri/target/shots/release/docket-kivon"
calls = {r["n"]: r["reply"] for r in map(json.loads, open(HERE.parent / "evidence/recorded-model-calls.jsonl"))}


def plan(goal, item="", text="", prop=""):
    return json.dumps({"gist": "scripted", "goal": goal, "item": item, "property": prop, "replaces": False, "text": text, "value": ""})


planner = [calls[33], calls[35], plan("chat", text="Here is a sample: <img src=x onerror=\"window.__pwned=1\"><script>window.__pwned=1</script> [link](javascript:alert(1))"),
           {"text": plan("chat", text="A late answer that must never appear."), "delay": 6}, calls[49],
           plan("send_reply", item="Invoice export is failing — Priya Shah", text="A workaround will be ready tomorrow."),
           json.dumps({"gist": "scripted", "goal": "create_file", "item": "window-check.md", "property": "", "replaces": False, "text": "Checked from the new window", "value": "Checked from the new window"}), calls[58]]
worker = [calls[36], calls[37]]

script = out / "script.js"
script.write_text(f"window.KIVON_STEP={json.dumps(step)};\n" + (HERE / "scenario.js").read_text())
env = dict(os.environ, KERNEL_MODEL_ADDR=f"127.0.0.1:{m91.PORT}", KERNEL_MODEL="qwen4", KERNEL_APP_BIN=str(binary),
           KIVON_SCRIPT=str(script), KIVON_SHOTS=str(out), KIVON_SIZE=size, KIVON_CONFIRM="early,approve,wait,approve")
env.pop("KERNEL_APPROVAL_TEST", None)
docket = str(REPO / "app/docket.sh")
m91.start_gate()
if data.exists():
    subprocess.run([docket, "stop", "--data", str(data)], env=env, capture_output=True)
    if not (data / ".docket-kernel-scratch").exists():
        raise SystemExit(f"refusing to clear {data}")
    import shutil
    shutil.rmtree(data)
m91.gate("POST", "/__mode", {"real": False, "category": None})
t = time.time()
r = subprocess.run([docket, "start", "--demo", "--ui", "web", "--no-app", "--data", str(data)], env=env, capture_output=True, text=True)
if r.returncode:
    raise SystemExit(r.stdout + r.stderr)
print("service up in", round(time.time() - t, 1), "s")
# The sample import is done; the script below is consumed by the window's turns only.
m91.gate("POST", "/__script", {"replies": planner, "worker": worker})
sock = str(data / ".kernel/d.sock")
curl = lambda *a: subprocess.run(["curl", "-s", "--unix-socket", sock, *a], capture_output=True, text=True).stdout
log = data / ".kernel/docketd.log"
try:
    if '"available":true' not in curl("http://localhost/v1/kernel/approver"):
        raise SystemExit("the service offers no approval window")
    t = time.time()
    curl("-X", "POST", "http://localhost/v1/kernel/approver")
    ready = None
    while time.time() - t < 150:
        text = log.read_text(errors="replace")
        if ready is None and "kivon-shot ready" in text:
            ready = round(time.time() - t, 2)
        if time.time() - t > 3 and '"open":false' in curl("http://localhost/v1/kernel/approver"):
            break
        time.sleep(0.2)
    print("window ready after", ready, "s")
finally:
    text = log.read_text(errors="replace")
    lines = [l for l in text.splitlines() if l.startswith(("kivon-", "corrupted", "double free", "free()", "malloc")) or "panicked" in l or "Segmentation" in l]
    (out / f"log-{step}-{size}.txt").write_text("\n".join(lines) + "\n")
    print("\n".join(lines))
    used = m91.gate("GET", "/__state")["used"]
    print("real generations counted by the gate:", used)
    subprocess.run([docket, "stop", "--data", str(data)], env=env, capture_output=True)
    script.unlink()
