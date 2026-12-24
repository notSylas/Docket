#!/usr/bin/env python3
"""qa-performance: the real service, worker and window with a stand-in model. Embeddings are real when Ollama has the
embedding model; NO generation reaches a model, so answer latencies are Docket's own overhead (evidence scripted-model).
Refused answers are timed separately from answered ones. Real-model answer latency comes from recorded traces."""
import contextlib, glob, json, os, pathlib, shutil, signal, statistics, subprocess, sys, tempfile, time, urllib.request

HERE = pathlib.Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[1] / "performance")]
from qalib import ROOT, Suite, gpu_lock  # noqa: E402
import procs  # noqa: E402
import scripted_model  # noqa: E402

suite = Suite("performance")
MAIN = pathlib.Path(os.environ.get("DOCKET_QA_RESOURCE_ROOT") or "/home/pc/Desktop/Rajdeep_Dev/Docket")
VENV = pathlib.Path(os.environ.get("DOCKET_OCR_VENV") or MAIN / "services/document-worker/.venv")
TARGET = pathlib.Path(os.environ.get("CARGO_TARGET_DIR") or ROOT / "target")
sys.path.insert(0, str(ROOT / "services/document-worker/tests/e2e"))
XVFB = os.environ.get("DOCKET_QA_XVFB") or str(MAIN / "services/visual-worker/vendor/usr/bin/Xvfb")
EMBED = "qwen3-embedding:0.6b"
REPEATS = 3


def build():
    """The release service and window of this checkout (incremental, offline)."""
    found = {"docketd": os.environ.get("DOCKET_QA_DOCKETD"), "window": os.environ.get("DOCKET_QA_WINDOW")}
    for key, cwd, args, name in (("docketd", ROOT, ["-p", "docketd"], "docketd"),
                                 ("window", ROOT / "apps/desktop/src-tauri", [], "docket-kivon")):
        if found[key]:
            continue
        log = suite.dir / f"build-{key}.log"
        with open(log, "wb") as out:
            code = subprocess.run(["cargo", "build", "--release", "--offline", "--locked", *args], cwd=cwd, stdout=out,
                                  stderr=subprocess.STDOUT, env=dict(os.environ, CARGO_TARGET_DIR=str(TARGET))).returncode
        if code:
            suite.case(f"build-{key}", f"Release build of {name}", "FAIL", "static", log.read_text(errors="replace")[-2000:],
                       artifacts=[log])
        else:
            found[key] = str(TARGET / "release" / name)
    return found


class Daemon:
    def __init__(self, binary, base, model_url):
        self.binary, self.data, self.sock = binary, base / "data", str(base / "d.sock")
        self.log = suite.dir / "docketd.log"
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKET_", "ALPHA_"))}
        env.update(HOME=str(base / "home"), XDG_DATA_HOME=str(base / "home/share"), XDG_CONFIG_HOME=str(base / "home/config"),
                   HF_HOME=os.environ.get("HF_HOME") or str(pathlib.Path.home() / ".cache/huggingface"), HF_HUB_OFFLINE="1",
                   PYTHONPATH=f"{ROOT}/tooling/alpha:{ROOT}/services/document-worker/src", PATH=f"{VENV}/bin:{os.environ['PATH']}",
                   DOCKET_DATA_DIR=str(self.data), DOCKET_SOCKET=self.sock, OLLAMA_HOST=model_url,
                   DOCKET_WORKER_CMD=f"{VENV}/bin/python -m docket worker")
        env["ALPHA_GEN_LOG"] = str(suite.dir / "standin-calls.jsonl")  # never the real generation ledger
        self.env, self.proc = env, None
        import harness
        self.http = harness.Daemon.__new__(harness.Daemon)  # reuse the e2e HTTP and SSE client on this socket
        self.http.sock = self.sock

    def start(self, timeout=180):
        """Seconds until the service reports a ready worker."""
        with open(self.log, "ab") as err:
            began = time.monotonic()
            self.proc = subprocess.Popen([self.binary], env=self.env, stdout=err, stderr=err, start_new_session=True)
        while time.monotonic() - began < timeout:
            if self.proc.poll() is not None:
                break
            with contextlib.suppress(OSError):
                if self.http.status()["worker"]["state"] == "up":
                    return time.monotonic() - began
            time.sleep(0.02)
        raise RuntimeError("service did not become ready: " + self.log.read_text(errors="replace")[-1500:])

    def stop(self, sig=signal.SIGTERM, wait=20):
        """Signal the service only; returns (seconds until it and every descendant are gone or None, survivors)."""
        pids = procs.tree(self.proc.pid)
        began = time.monotonic()
        self.proc.send_signal(sig)
        with contextlib.suppress(subprocess.TimeoutExpired):
            self.proc.wait(wait)
        left = procs.alive(pids)
        while left and time.monotonic() - began < wait:
            time.sleep(0.05)
            self.proc.poll()
            left = procs.alive(pids)
        took = None if left else time.monotonic() - began
        for pid in left:  # our own descendants
            with contextlib.suppress(ProcessLookupError):
                os.kill(pid, signal.SIGKILL)
        self.proc = None
        return took, left


def p50(values):
    return round(statistics.median(values), 3)


def add(name, values, unit="s", state=""):
    if values:
        suite.metric(name, p50(values), unit, state, len(values))


def import_file(daemon, path, timeout=600):
    began = time.monotonic()
    code, body = daemon.http.request("POST", "/v1/imports", {"paths": [str(path)]})
    if code not in (200, 202):
        raise RuntimeError(f"import refused: {code} {body}")
    while time.monotonic() - began < timeout:
        _, state = daemon.http.request("GET", f"/v1/imports/{body['import_id']}")
        if state["state"] in ("succeeded", "partial", "failed", "cancelled"):
            return time.monotonic() - began, state
        time.sleep(0.05)
    raise RuntimeError("import timed out")


def unload():
    """Take the embedding model out of GPU memory (no generation)."""
    with contextlib.suppress(Exception):
        urllib.request.urlopen(urllib.request.Request(
            "http://127.0.0.1:11434/api/embed", data=json.dumps({"model": EMBED, "keep_alive": 0}).encode()), timeout=30).read()
        time.sleep(3)


def cleanup_case(case_id, title, took, left):
    suite.case(case_id, title, "FAIL" if left else "PASS", "scripted-model",
               f"survivors after 20 s: {sorted(left)}" if left else f"all processes gone after {took:.2f} s", took)


def service_checks(binary, base, model):
    daemon = Daemon(binary, base, model.url)
    try:
        cold = daemon.start()
        warm = []
        for _ in range(REPEATS):
            took, left = daemon.stop()
            warm.append(daemon.start())
        add("service_start_to_ready", [cold], state="cold")
        add("service_start_to_ready", warm, state="warm")
        suite.case("service-start", "Service and worker start (cold: empty library; warm: restart)", "PASS", "deterministic",
                   f"cold {cold:.2f} s (OS file cache not dropped), warm median {p50(warm)} s")

        sampler = procs.Sampler(daemon.proc.pid)
        docs = sorted((ROOT / "tooling/alpha/sample-docs").iterdir())
        times, notes, failed = [], [], []
        for doc in docs:
            seconds, state = import_file(daemon, doc)
            chunks = sum(f.get("chunks", 0) for f in state["files"])
            notes.append(f"{doc.name}: {seconds:.1f} s, {state['state']}, {chunks} chunk(s)")
            if state["state"] != "succeeded" or not chunks:
                failed.append(f"{doc.name}: {json.dumps(state)[:600]}")
            times.append(seconds)
            suite.metric(f"ingest {doc.suffix[1:]} ({doc.stat().st_size // 1024} KiB)", round(seconds, 2), "s", "cold")
        suite.case("ingestion", f"Import of {len(docs)} sample documents through the service (each a new import process)",
                   "FAIL" if failed else "PASS", "deterministic", "\n".join(failed or notes), round(sum(times), 1))

        questions = ["What is the notice period in the supplier agreement?", "What is the price of the flat white on the menu?",
                     "How many days of annual leave does the staff handbook give?", "What were total sales in March 2026?",
                     "Who can approve a refund according to the handbook?", "What is the airspeed of an unladen swallow?"]
        wall = {"answered": [], "refused": []}
        phases, errors, log = {}, [], []
        for turn in range(REPEATS):
            for question in questions:
                began = time.monotonic()
                task = daemon.http.ask(question)
                seconds = time.monotonic() - began
                result = task.result
                if not result:
                    errors.append(f"{question}: {task.state} {task.events[-2:]}")
                    continue
                kind = "refused" if result.get("abstained") else "answered"
                wall[kind].append(seconds)
                log.append(dict(q=question, kind=kind, seconds=round(seconds, 3), answer=result.get("answer"),
                                timings=result.get("timings")))
                if turn:  # the first round includes one-off loading
                    for name, value in ((result.get("timings") or {}).get("by_phase") or {}).items():
                        phases.setdefault((kind, name), []).append(value)
                elif question == questions[0]:
                    add("first_answer_after_start (scripted model)", [seconds], state="cold")
        sampler.stop()
        (suite.dir / "answers.json").write_text(json.dumps(log, indent=1))
        add("answer_pipeline answered (scripted model)", wall["answered"][1:], state="warm")
        add("answer_pipeline REFUSED (scripted model, not an answer latency)", wall["refused"], state="warm")
        for (kind, name), values in sorted(phases.items()):
            if kind == "answered" and name != "generation":
                label = "retrieval (search incl. query embedding)" if name == "search" else f"phase {name}"
                add(label, [v * 1000 for v in values], "ms", "warm")
        planning = []
        for entry in log[len(questions):]:
            by = (entry["timings"] or {}).get("by_phase") or {}
            if entry["kind"] == "answered" and by:
                planning.append(1000 * sum(v for k, v in by.items() if k not in ("search", "generation", "citation_validation")))
        add("deterministic planning and prompt assembly (all phases except search, generation, validation)", planning, "ms", "warm")
        detail = f"{len(wall['answered'])} answered, {len(wall['refused'])} refused, {len(errors)} without a result; " \
                 f"{model.generations} stand-in generations, {model.embeds} embedding requests"
        ok = not errors and wall["answered"]
        suite.case("answer-pipeline", "Questions through the real service and worker with a stand-in model",
                   "PASS" if ok else "FAIL", "scripted-model", "\n".join([detail, *errors[:5]]))
        suite.metric("peak_rss service+worker+import (RSS sum)", round(sampler.peak_rss / 2**20), "MiB")
        suite.metric("cpu_seconds service+worker+import", round(sampler.cpu_seconds, 1), "cpu-s")

        cleanup_case("cleanup-service-sigterm", "Stopping the service leaves no worker behind", *daemon.stop())
        daemon.start()
        cleanup_case("cleanup-service-sigkill", "Killing the service (kill -9) leaves no worker behind",
                     *daemon.stop(signal.SIGKILL))
        return daemon, sampler
    finally:
        if daemon.proc is not None:
            daemon.stop()


def window_ids(display):
    out = subprocess.run(["xwininfo", "-root", "-tree"], env=dict(os.environ, DISPLAY=display), capture_output=True,
                         text=True).stdout
    found = []
    for line in out.splitlines():
        parts = line.split()
        if parts and parts[0].startswith("0x") and ("kivon" in line.lower() or "docket" in line.lower()):
            info = subprocess.run(["xwininfo", "-id", parts[0]], env=dict(os.environ, DISPLAY=display),
                                  capture_output=True, text=True).stdout
            if "IsViewable" in info and "Width: 10\n" not in info:
                found.append(parts[0])
    return found


def window_checks(binary, docketd, base, model):
    if not (os.path.exists(XVFB) and shutil.which("dbus-run-session") and shutil.which("xwininfo")):
        suite.case("window-start", "Window start", "BLOCKED", "static", "needs Xvfb, dbus-run-session and xwininfo (qa-doctor)")
        return
    read, write = os.pipe()
    xvfb = subprocess.Popen([XVFB, "-displayfd", str(write), "-screen", "0", "1440x900x24", "-nolisten", "tcp"],
                            pass_fds=[write], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    os.close(write)
    daemon = Daemon(docketd, base, model.url)
    daemon.env.update(DOCKET_KERNEL="on", DOCKET_KERNEL_INTERPRET="on", DOCKET_KERNEL_COGNITION="on",
                      DOCKET_KERNEL_EMBED=EMBED, DOCKET_KERNEL_MODEL_ADDR=model.url.removeprefix("http://"))
    group = None
    try:
        display = ":" + os.read(read, 16).decode().strip()
        daemon.start()
        env = dict(daemon.env, DISPLAY=display, GDK_BACKEND="x11", WEBKIT_DISABLE_COMPOSITING_MODE="1",
                   XDG_RUNTIME_DIR=str(base / "run"))
        for key in ("WAYLAND_DISPLAY", "DBUS_SESSION_BUS_ADDRESS"):
            env.pop(key, None)
        os.makedirs(env["XDG_RUNTIME_DIR"], mode=0o700, exist_ok=True)
        times, rss, cpu, closes = [], [], [], []
        for run in range(1 + REPEATS):
            with open(suite.dir / "window.log", "ab") as err:
                began = time.monotonic()
                app = subprocess.Popen(["dbus-run-session", "--", binary], env=env, stdout=err, stderr=err, start_new_session=True)
            group = app.pid
            sampler = procs.Sampler(app.pid)
            while not window_ids(display):
                if app.poll() is not None or time.monotonic() - began > 60:
                    sampler.stop()
                    raise RuntimeError("no window appeared: " + (suite.dir / "window.log").read_text(errors="replace")[-1500:])
                time.sleep(0.02)
            times.append(time.monotonic() - began)
            time.sleep(3)  # let the page load before reading memory
            if run == REPEATS:
                shot = suite.dir / "window.png"
                subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "x11grab", "-video_size", "1440x900", "-i",
                                display, "-frames:v", "1", str(shot)], timeout=30)
            sampler.stop()
            rss.append(sampler.peak_rss / 2**20)
            cpu.append(sampler.cpu_seconds)
            pids = procs.tree(app.pid)
            end = time.monotonic()
            os.killpg(app.pid, signal.SIGTERM)  # the window, its web processes and private bus (our own group)
            with contextlib.suppress(subprocess.TimeoutExpired):
                app.wait(10)
            while procs.alive(pids) and time.monotonic() - end < 10:
                time.sleep(0.05)
            closes.append((time.monotonic() - end, procs.alive(pids)))
            for pid in closes[-1][1]:
                with contextlib.suppress(ProcessLookupError):
                    os.kill(pid, signal.SIGKILL)
            group = None
        add("window_launch_to_mapped", times[:1], state="cold")
        add("window_launch_to_mapped", times[1:], state="warm")
        add("peak_rss window and web processes (RSS sum, 3 s after mapping)", rss, "MiB")
        add("cpu_seconds window start (3 s)", cpu, "cpu-s")
        suite.case("window-start", "Window starts on a private display (time until the window is mapped, not until painted)",
                   "PASS", "deterministic", f"cold {times[0]:.2f} s, warm median {p50(times[1:])} s",
                   artifacts=[p for p in [suite.dir / "window.png"] if p.exists()])
        left = set().union(*(c[1] for c in closes))
        cleanup_case("cleanup-window", "Terminating the window leaves no process of its group", max(c[0] for c in closes), left)
    finally:
        if group:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(group, signal.SIGKILL)
        if daemon.proc is not None:
            daemon.stop()
        xvfb.terminate()
        xvfb.wait(10)
        os.close(read)


def recorded_traces():
    """Real-model wall times recorded by earlier qualification runs (no model call here)."""
    pattern = str(MAIN / "research/intelligence-recovery/*/closure/regression43_final5/raw/*.json")
    values = []
    for path in glob.glob(pattern):
        with contextlib.suppress(Exception):
            stack = [json.load(open(path))]
            while stack:
                node = stack.pop()
                if isinstance(node, dict):
                    if isinstance(node.get("by_phase"), dict) and isinstance(node.get("total_s"), (int, float)):
                        values.append(node["total_s"])
                        break
                    stack += list(node.values())
                elif isinstance(node, list):
                    stack += node
    if values:
        values.sort()
        suite.metric("RECORDED real-model answer wall p50 (earlier run final5, not this build)", round(p50(values), 2), "s", "", len(values))
        suite.metric("RECORDED real-model answer wall p90 (earlier run final5, not this build)",
                     round(values[int(0.9 * (len(values) - 1))], 2), "s", "", len(values))


def main():
    binaries = build()
    base = pathlib.Path(tempfile.mkdtemp(prefix="qa-perf-"))
    real = False
    with contextlib.suppress(Exception):
        with urllib.request.urlopen("http://127.0.0.1:11434/api/tags", timeout=4) as r:
            real = any(m["name"] == EMBED for m in json.load(r)["models"])
    model = scripted_model.Server("http://127.0.0.1:11434" if real else None, suite.dir / "model-requests.jsonl")
    try:
        if binaries["docketd"]:
            with gpu_lock():
                if real:
                    unload()
                before = procs.vram()
                try:
                    _, sampler = service_checks(binaries["docketd"], base / "a", model)
                    if real and sampler.peak_vram is not None:
                        suite.metric("vram_peak_increase while embeddings loaded (whole GPU)",
                                     round(max(0, sampler.peak_vram - before) / 2**20), "MiB")
                finally:
                    if real:
                        unload()
            suite.case("embeddings", "Embedding model used for ingestion and retrieval", "PASS" if real else "BLOCKED",
                       "real-model" if real else "scripted-model",
                       f"real {EMBED} on local Ollama" if real else "Ollama or the model missing: hashed stand-in vectors used")
        if binaries["docketd"] and binaries["window"]:
            stub = scripted_model.Server(None)
            try:
                window_checks(binaries["window"], binaries["docketd"], base / "b", stub)
            finally:
                stub.close()
        recorded_traces()
    except Exception as exc:  # noqa: BLE001 - recorded as a failure, the metrics taken so far are kept
        import traceback
        suite.case("harness", "Performance run completed", "FAIL", "static", f"{exc}\n{traceback.format_exc()[-2000:]}")
    finally:
        model.close()
        shutil.rmtree(base, ignore_errors=True)
    suite.finish()


if __name__ == "__main__":
    (suite.dir / "model-requests.jsonl").unlink(missing_ok=True)
    main()
