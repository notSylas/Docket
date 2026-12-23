"""Launch the real Renaissance window (test build with scripted pictures) on its own Xvfb display against the real docketd,
a scratch worker and a scripted model server. Nothing touches the user's display or ~/.local/share/docket.
usage: run_desktop.py OUTDIR [WIDTHxHEIGHT]"""
import json, os, pathlib, shutil, signal, socket, subprocess, sys, time

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[4]
out = pathlib.Path(sys.argv[1]).resolve()
size = sys.argv[2] if len(sys.argv) > 2 else "1100x760"
SCRATCH = pathlib.Path(os.environ.get("DESKTOP_SCRATCH", "/tmp/claude-1000/s/245365216758/scratchpad/desktop-run"))
XVFB = pathlib.Path("/home/pc/Desktop/Rajdeep_Dev/Local_Agent-ascension/app/visual/vendor/usr/bin/Xvfb")
APP = REPO / "apps/desktop/src-tauri/target/shots/release/docket-kivon"
DAEMON = REPO / "target/debug/docketd"
DISPLAY = ":97"

if SCRATCH.exists():
    shutil.rmtree(SCRATCH)
for d in ("data", "state", "home", "rt"):
    (SCRATCH / d).mkdir(parents=True)
out.mkdir(parents=True, exist_ok=True)


def free_port():
    s = socket.socket(); s.bind(("127.0.0.1", 0)); p = s.getsockname()[1]; s.close(); return p


def plan(text):
    return {"text": json.dumps({"action": "reply", "relation": "new", "text": text, "uses": "none"})}


def ask(q):
    return {"text": json.dumps({"action": "documents.ask", "relation": "new", "arguments": {"question": q}})}


script = [ask("What was expenditure in March?"), ask("What was revenue in January?"), ask("What is the notice period for the studio?"),
          plan("Glazing seals the clay and makes it watertight."),
          {**plan("A late answer that must never appear."), "delay": 8}, ask("What was expenditure in April?")]
(SCRATCH / "script.json").write_text(json.dumps(script))
port = free_port()
procs = []


def start(name, cmd, env=None, **kw):
    log = open(SCRATCH / f"{name}.log", "w")
    p = subprocess.Popen(cmd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True, **kw)
    procs.append((name, p))
    return p


report = {"display": DISPLAY, "size": size}
try:
    # Own display. If something is already there, stop rather than share it.
    assert not pathlib.Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists(), "display :97 is in use"
    start("xvfb", [str(XVFB), DISPLAY, "-screen", "0", "1280x900x24", "-nolisten", "tcp", "-noreset"])
    t0 = time.time()
    while not pathlib.Path(f"/tmp/.X11-unix/X{DISPLAY[1:]}").exists():
        assert time.time() - t0 < 15, "Xvfb did not start"
        time.sleep(0.1)
    start("model", ["python3", str(HERE / "model.py"), str(port), str(SCRATCH / "script.json"), str(SCRATCH / "model-calls.jsonl")])
    sock = SCRATCH / "rt/d.sock"
    denv = {"PATH": os.environ["PATH"], "HOME": str(SCRATCH / "home"), "XDG_RUNTIME_DIR": str(SCRATCH / "rt"), "DOCKET_SOCKET": str(sock),
            "DOCKET_DATA_DIR": str(SCRATCH / "data"), "DOCKET_WORKER_CMD": f"python3 {HERE / 'worker.py'} {SCRATCH / 'state'}",
            "DOCKET_KERNEL": "on", "DOCKET_KERNEL_DIR": str(SCRATCH / "data/kernel"), "DOCKET_KERNEL_MODEL_ADDR": f"127.0.0.1:{port}",
            "DOCKET_KERNEL_MODEL": "scripted", "ALPHA_GEN_LOG": str(SCRATCH / "generations.jsonl"), "ALPHA_GEN_CAP": "40"}
    d = start("daemon", [str(DAEMON)], env=denv)
    t0 = time.time()
    while True:
        r = subprocess.run(["curl", "-s", "--unix-socket", str(sock), "http://localhost/v1/status"], capture_output=True, text=True)
        if '"state":"up"' in r.stdout.replace(" ", ""):
            break
        assert time.time() - t0 < 30 and d.poll() is None, "daemon did not come up: " + (SCRATCH / "daemon.log").read_text()[-800:]
        time.sleep(0.3)
    report["daemon_up_s"] = round(time.time() - t0, 2)
    script_js = out / "script.js"
    script_js.write_text((HERE / "scenario.js").read_text())
    aenv = {"PATH": os.environ["PATH"], "HOME": str(SCRATCH / "home"), "XDG_DATA_HOME": str(SCRATCH / "home/data"), "XDG_CACHE_HOME": str(SCRATCH / "home/cache"),
            "XDG_CONFIG_HOME": str(SCRATCH / "home/config"), "XDG_RUNTIME_DIR": str(SCRATCH / "rt"), "DISPLAY": DISPLAY, "GDK_BACKEND": "x11",
            "WEBKIT_DISABLE_COMPOSITING_MODE": "1", "WEBKIT_DISABLE_DMABUF_RENDERER": "1", "LIBGL_ALWAYS_SOFTWARE": "1", "NO_AT_BRIDGE": "1",
            "DOCKET_SOCKET": str(sock), "KIVON_SCRIPT": str(script_js), "KIVON_SHOTS": str(out), "KIVON_SIZE": size}
    t0 = time.time()
    app = start("app", [str(APP)], env=aenv)
    try:
        app.wait(timeout=240)
    except subprocess.TimeoutExpired:
        report["app"] = "TIMEOUT"
    report["app_exit_code"] = app.returncode
    report["app_seconds"] = round(time.time() - t0, 1)
finally:
    # Graceful shutdown: the daemon gets SIGTERM and must remove its socket and its worker.
    report["leftover_before_stop"] = [n for n, p in procs if p.poll() is None]
    for name, p in procs:
        if name == "daemon" and p.poll() is None:
            t = time.time()
            p.send_signal(signal.SIGTERM)
            try:
                p.wait(timeout=20)
                report["daemon_exit_code"] = p.returncode
                report["daemon_stop_s"] = round(time.time() - t, 2)
            except subprocess.TimeoutExpired:
                report["daemon_exit_code"] = "NO EXIT ON SIGTERM"
    report["socket_removed"] = not (SCRATCH / "rt/d.sock").exists()
    time.sleep(0.5)
    ps = subprocess.run(["pgrep", "-af", str(SCRATCH)], capture_output=True, text=True).stdout.strip().splitlines()
    report["worker_or_other_children_after_daemon_stop"] = [l for l in ps if "model.py" not in l and "Xvfb" not in l]
    for name, p in procs:
        if p.poll() is None:
            try:
                os.killpg(p.pid, signal.SIGTERM)
            except ProcessLookupError:
                pass
    time.sleep(1)
    report["leftover_after_all"] = subprocess.run(["pgrep", "-af", f"{SCRATCH}|{HERE}|X97|:97"], capture_output=True, text=True).stdout.strip().splitlines()
    for name in ("app", "daemon", "model", "xvfb"):
        f = SCRATCH / f"{name}.log"
        if f.exists():
            shutil.copy(f, out / f"{name}.log")
    if (SCRATCH / "model-calls.jsonl").exists():
        shutil.copy(SCRATCH / "model-calls.jsonl", out / "scripted-model-calls.jsonl")
        report["scripted_model_calls"] = len((SCRATCH / "model-calls.jsonl").read_text().splitlines())
    if (out / "script.js").exists():
        (out / "script.js").unlink()
    (out / "run-report.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
