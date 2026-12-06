"""DQC-2 diagnostic run through the REAL docketd + REAL worker (docket worker) with REAL model inference.
A counting proxy sits between the worker and Ollama (counts /api/generate and /api/chat requests; hard cap, then 503).
  PY -I diag_daemon.py LIBDIR OUT.jsonl [--cap 45] [--ids ...]    (LIBDIR = a scratch data dir that holds docket.sqlite3)
The implementation is NOT touched during the run. One attempt per question, no retries. Stops at once on a citation outside
the corpus or a daemon/worker integrity failure; continues after ordinary accuracy failures."""
import argparse, http.client, http.server, json, os, shutil, sys, tempfile, threading, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
REPO = HERE.parent.parent
sys.path.insert(0, str(REPO / "backend" / "tests" / "e2e"))
sys.path.insert(0, str(HERE))
UPSTREAM = ("127.0.0.1", 11434)


class Counter:
    def __init__(self, cap):
        self.cap, self.n, self.log, self.lock = cap, 0, [], threading.Lock()


def make_proxy(counter):
    class H(http.server.BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def _fwd(self):
            body = self.rfile.read(int(self.headers.get("content-length") or 0))
            gen = self.command == "POST" and self.path.split("?")[0] in ("/api/generate", "/api/chat")
            if gen:
                with counter.lock:
                    if counter.n >= counter.cap:
                        self.send_response(503); self.send_header("content-length", "0"); self.end_headers(); return
                    counter.n += 1
                    counter.log.append({"t": time.time(), "path": self.path})
            c = http.client.HTTPConnection(*UPSTREAM, timeout=600)
            c.request(self.command, self.path, body=body, headers={k: v for k, v in self.headers.items() if k.lower() not in ("host", "content-length")} | {"content-length": str(len(body))})
            r = c.getresponse()
            self.send_response(r.status)
            for k, v in r.getheaders():
                if k.lower() not in ("transfer-encoding", "connection", "content-length"):
                    self.send_header(k, v)
            self.send_header("transfer-encoding", "chunked"); self.end_headers()
            while chunk := r.read1(65536):
                self.wfile.write(f"{len(chunk):x}\r\n".encode() + chunk + b"\r\n"); self.wfile.flush()
            self.wfile.write(b"0\r\n\r\n"); self.wfile.flush()
            c.close()
        do_GET = do_POST = do_DELETE = do_HEAD = _fwd

        def log_message(self, *a):
            pass
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), H)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("lib"); ap.add_argument("out"); ap.add_argument("--cap", type=int, default=45)
    ap.add_argument("--ids", default=""); ap.add_argument("--timeout", type=int, default=300)
    a = ap.parse_args()
    import harness as eh
    import devsetup
    spec = {q["id"]: q for q in json.loads((REPO / "evals" / "dqc1" / "spec.json").read_text())["questions"]}
    sel = json.loads((HERE / "selection_diag.json").read_text())
    ids = a.ids.split(",") if a.ids else [i for c in sel["chosen"].values() for i in c]
    counter = Counter(a.cap); proxy = make_proxy(counter)
    base = Path(tempfile.mkdtemp(prefix="dk-diag-"))
    extra = {k: ("true" if v == "true" else v) for k, v in devsetup.FLAGS.items()}
    extra = {"DOCKET_" + k: v for k, v in devsetup.FLAGS.items()}
    extra.update(DOCKET_WORKER_CMD=f"{REPO}/backend/.venv/bin/docket worker", OLLAMA_HOST=f"http://127.0.0.1:{proxy.server_address[1]}",
                 DOCKET_EMBED_TOKENIZER="")
    d = eh.Daemon(base, data_dir=Path(a.lib), extra_env=extra, name="diag")
    d.env.pop("DOCKET_EMBED_TOKENIZER", None); d.env["OLLAMA_HOST"] = extra["OLLAMA_HOST"]
    d.start(wait_up=False); d.wait_up(timeout=300)
    corpus = set(json.loads((REPO / "evals" / "dqc1" / "spec.json").read_text())["documents"])
    done = {json.loads(l)["id"] for l in open(a.out)} if Path(a.out).exists() else set()
    for i in ids:
        if i in done:
            continue
        item = spec[i]
        if item.get("history"):
            print(i, "skipped: the daemon API has no history parameter (follow-up)", flush=True)
            with open(a.out, "a") as f:
                f.write(json.dumps({"id": i, "skipped": "follow-up: daemon ask has no conversation history parameter"}) + "\n")
            continue
        before = counter.n; t = time.time()
        try:
            task = d.ask(item["question"], deadline_ms=a.timeout * 1000)
            res = task.result or {}
            row = {"id": i, "state": task.state, "answer": res.get("answer"), "abstained": res.get("abstained"),
                   "citations": [{"label": c["label"], "doc": c["source_display_name"]} for c in res.get("citations", [])],
                   "timings": res.get("timings"), "meta": {k: v for k, v in res.items() if k not in ("answer", "citations", "timings", "abstained")}}
        except Exception as exc:  # noqa: BLE001
            row = {"id": i, "error": f"{type(exc).__name__}: {exc}"[:300]}
        row.update(gen_calls=counter.n - before, seconds=round(time.time() - t, 2), cumulative_calls=counter.n, cap=counter.cap)
        outside = [c["doc"] for c in row.get("citations", []) if c["doc"].rsplit("/", 1)[-1] not in corpus]
        row["citation_outside_corpus"] = outside
        with open(a.out, "a") as f:
            f.write(json.dumps(row) + "\n")
        print(i, row.get("state"), "calls", row["gen_calls"], "cum", counter.n, f'{row["seconds"]}s', (row.get("answer") or row.get("error") or "")[:90].replace("\n", " "), flush=True)
        if outside:
            print("STOP: citation outside the corpus", outside); break
        if counter.n >= counter.cap:
            print("budget exhausted; coverage incomplete"); break
    d.stop(); shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    main()
