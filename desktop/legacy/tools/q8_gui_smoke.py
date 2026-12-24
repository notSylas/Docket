#!/usr/bin/env python3
"""Q8 GUI smoke: the real docket-app window on a private Xvfb display, driven by its debug script hook (DOCKET_APP_SCRIPT).

AUTOMATED, NOT HUMAN, NO REAL MODEL: the model is a scripted loopback server, the documents are made up, the display is a
virtual one, and input is the app's own debug-hook calls (not physical clicks). Everything lives in a scratch folder.

  q8_gui_smoke.py --app TARGET/debug/docket-app --daemon TARGET/debug/docketd --xvfb PATH --out DIR [--keep]

Scenario A: ask (partial) -> open the citation (source passage) -> ask (complete) -> ask (slow) -> Stop -> quit, then check
that no daemon or worker process is left. Scenario B: start, then send the app SIGTERM mid-session; same check.
"""
import argparse, json, os, shutil, signal, subprocess, sys, tempfile, threading, time, zlib, struct
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = os.path.dirname(os.path.abspath(__file__))
WORKER = os.path.join(HERE, "..", "tests", "fixtures", "q8_worker.py")


def ask_doc(q):
    return json.dumps({"action": "documents.ask", "relation": "new", "arguments": {"question": q}})


def model_server(queue):
    class H(BaseHTTPRequestHandler):
        def do_POST(self):
            n = int(self.headers.get("content-length", 0)); self.rfile.read(n)
            text, delay = queue.pop(0) if queue else ("unscripted", 0)
            time.sleep(delay)
            out = json.dumps({"message": {"role": "assistant", "content": text}, "done": True}).encode()
            self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)
        def log_message(self, *a): pass
    srv = ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def processes_of(sock):
    needle = ("DOCKET_SOCKET=%s" % sock).encode()
    found = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        if int(pid) == os.getpid():
            continue
        try:
            env = open("/proc/%s/environ" % pid, "rb").read().split(b"\0")
            stat = open("/proc/%s/stat" % pid).read().rsplit(") ", 1)[1]
            cmd = open("/proc/%s/cmdline" % pid, "rb").read().replace(b"\0", b" ").decode(errors="replace")
        except OSError:
            continue
        if needle in env and not stat.startswith("Z"):
            found.append((int(pid), cmd[:90]))
    return found


def ppm_to_png(src, dst):
    with open(src, "rb") as f:
        assert f.readline().strip() == b"P6"
        w, h = map(int, f.readline().split()); f.readline(); data = f.read()
    raw = b"".join(b"\0" + data[y * w * 3:(y + 1) * w * 3] for y in range(h))
    def chunk(t, d):
        c = struct.pack(">I", len(d)) + t + d
        return c + struct.pack(">I", zlib.crc32(t + d) & 0xFFFFFFFF)
    open(dst, "wb").write(b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0)) + chunk(b"IDAT", zlib.compress(raw)) + chunk(b"IEND", b""))


def run(args, scenario, out):
    scratch = tempfile.mkdtemp(prefix="docket-q8-gui-")
    os.makedirs(os.path.join(scratch, "state")); os.makedirs(os.path.join(scratch, "run"), mode=0o700)
    sock = os.path.join(scratch, "run", "d.sock")
    queue = []
    srv = model_server(queue)
    port = srv.server_address[1]
    settings = os.path.join(scratch, "app-settings.json")
    json.dump({"model_endpoint": "localhost:%d" % port}, open(settings, "w"))
    if scenario == "A":
        queue += [(ask_doc("What is the rent? [outcome=partial]"), 0), (ask_doc("What is the rent? [outcome=complete]"), 0),
                  (ask_doc("What is the deposit? [outcome=complete]"), 20)]
        steps = ["wait 2", "new", "ready", "ask What is the rent?", "idle", "source 0", "wait 1.5", "shot %s" % os.path.join(out, "A1_partial_with_source.ppm"),
                 "ask What is the rent, complete this time?", "idle", "shot %s" % os.path.join(out, "A2_complete.ppm"),
                 "ask And the deposit?", "wait 1.5", "stop", "wait 2", "shot %s" % os.path.join(out, "A3_stopped.ppm"), "quit"]
    else:
        queue += [(ask_doc("What is the rent? [outcome=complete]"), 0)]
        steps = ["wait 2", "new", "ready", "ask What is the rent?", "idle", "wait 60"]
    script = os.path.join(scratch, "script.txt"); open(script, "w").write("\n".join(steps) + "\n")
    disp = ":%d" % (90 + os.getpid() % 9)
    xv_env = dict(os.environ, LD_LIBRARY_PATH=os.path.join(os.path.dirname(args.xvfb), "..", "lib", "x86_64-linux-gnu"))
    xvfb = subprocess.Popen([args.xvfb, disp, "-screen", "0", "1400x900x24", "-nolisten", "tcp"], env=xv_env, stderr=subprocess.DEVNULL, stdout=subprocess.DEVNULL)
    time.sleep(1.5)
    env = dict(os.environ, DISPLAY=disp, HOME=os.path.join(scratch, "home"), XDG_RUNTIME_DIR=os.path.join(scratch, "run"), XDG_CONFIG_HOME=os.path.join(scratch, "cfg"),
               DOCKET_SOCKET=sock, DOCKETD_BIN=args.daemon, DOCKET_APP_SETTINGS=settings, DOCKET_APP_SCRIPT=script, DOCKET_APP_SIZE="1300x800",
               DOCKET_WORKER_CMD="python3 %s %s" % (os.path.abspath(WORKER), os.path.join(scratch, "state")), DOCKET_DATA_DIR=os.path.join(scratch, "data"),
               DOCKET_KERNEL="on", DOCKET_KERNEL_DIR=os.path.join(scratch, "kernel"), DOCKET_KERNEL_MODEL="scripted", DOCKET_HEALTH_INTERVAL_MS="0",
               ALPHA_GEN_LOG=os.path.join(scratch, "generations.jsonl"), WINIT_UNIX_BACKEND="x11")
    env.pop("WAYLAND_DISPLAY", None); env.pop("DOCKET_KERNEL_CLIENT", None); env.pop("DOCKET_SHARED_DAEMON", None)
    os.makedirs(env["HOME"]); os.makedirs(env["XDG_CONFIG_HOME"])
    log = open(os.path.join(out, "app_%s.log" % scenario), "w")
    app = subprocess.Popen([args.app], env=env, stderr=log, stdout=log)
    result = {"scenario": scenario}
    try:
        if scenario == "A":
            result["exit_code"] = app.wait(timeout=90)
        else:
            t0 = time.time()
            while time.time() - t0 < 45 and "script: wait 60" not in open(log.name).read():
                time.sleep(0.5)
            result["running_before_signal"] = [c for _, c in processes_of(sock)]
            app.send_signal(signal.SIGTERM)
            result["exit_code"] = app.wait(timeout=30)
    except subprocess.TimeoutExpired:
        result["timeout"] = True; app.kill()
    deadline = time.time() + 10
    while processes_of(sock) and time.time() < deadline:
        time.sleep(0.3)
    result["left_running"] = processes_of(sock)
    result["socket_left"] = os.path.exists(sock)
    result["script_log"] = [l.strip() for l in open(log.name) if l.startswith("script")]
    result["model_calls_remaining_in_queue"] = len(queue)
    for f in os.listdir(out):
        if f.endswith(".ppm"):
            ppm_to_png(os.path.join(out, f), os.path.join(out, f[:-4] + ".png")); os.remove(os.path.join(out, f))
    xvfb.terminate(); xvfb.wait(5); srv.shutdown()
    for _, _ in processes_of(sock):
        pass
    shutil.rmtree(scratch, ignore_errors=True)
    return result


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    for a in ("app", "daemon", "xvfb", "out"):
        ap.add_argument("--" + a, required=True)
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    results = [run(args, s, args.out) for s in ("A", "B")]
    json.dump(results, open(os.path.join(args.out, "gui_smoke_result.json"), "w"), indent=2)
    print(json.dumps(results, indent=2))
    ok = all(not r["left_running"] and not r["socket_left"] and not r.get("timeout") for r in results)
    sys.exit(0 if ok else 1)
