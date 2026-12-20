"""A recording gate in front of the local Ollama. Every generation Docket asks for passes through it.

Scripted mode answers from a queue and spends nothing. Real mode reserves a slot in the approved allowance *before*
forwarding, so cancelled and failed attempts are counted, and refuses when a category is used up.

    python3 gate.py PORT LEDGER.jsonl CAPTURE.jsonl
    POST /__mode {"real": true, "category": "forensic"}     POST /__script {"replies": ["..."]}     GET /__state
"""
import fcntl, http.client, json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

UPSTREAM = ("127.0.0.1", 11434)
CAPS = {"forensic": 20, "screening": 30, "resolver": 20, "final": 30, "integrated": 15, "contingency": 5}

state = {"real": False, "category": None, "script": [], "match": "", "lock": threading.Lock()}


def used(ledger, category=None):
    try:
        with open(ledger) as f:
            rows = [json.loads(l) for l in f if l.strip()]
    except FileNotFoundError:
        return 0
    return sum(1 for r in rows if r.get("event") == "attempt" and (category is None or r["category"] == category))


def append(path, row):
    with open(path, "a") as f:
        fcntl.flock(f, fcntl.LOCK_EX)
        f.write(json.dumps(row) + "\n")


def reserve(ledger, model):
    with state["lock"]:
        category = state["category"]
        n = used(ledger, category)
        if category not in CAPS or n >= CAPS[category]:
            return None
        seq = used(ledger) + 1
        append(ledger, {"event": "attempt", "n": seq, "category": category, "model": model, "t": time.time()})
        return seq


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a):
        pass

    def send_json(self, code, value):
        body = json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Connection", "close")
        self.end_headers()
        self.wfile.write(body)
        self.close_connection = True

    def do_GET(self):
        if self.path == "/__state":
            return self.send_json(200, {"real": state["real"], "category": state["category"], "queued": len(state["script"]),
                                        "used": {c: used(LEDGER, c) for c in CAPS}})
        self.forward(None)

    def do_HEAD(self):
        self.forward(None)

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/__mode":
            v = json.loads(raw)
            state.update(real=bool(v.get("real")), category=v.get("category"))
            return self.send_json(200, {"ok": True})
        if self.path == "/__script":
            v = json.loads(raw)
            state["script"], state["match"] = list(v["replies"]), v.get("match", "CONTEXT" )
            return self.send_json(200, {"ok": True})
        if self.path not in ("/api/chat", "/api/generate", "/v1/chat/completions"):
            return self.forward(raw)
        body = json.loads(raw)
        if not body.get("messages") and not body.get("prompt"):
            return self.forward(raw)  # load or unload only
        append(CAPTURE, {"t": time.time(), "category": state["category"], "real": state["real"], "body": body})
        if not state["real"]:
            with state["lock"]:
                # Only planner requests consume the script; a document worker's own call gets an abstention.
                planner = any(m in json.dumps(body.get("messages") or body.get("prompt")) for m in ("Conversation state (data", "CONTEXT:"))
                text = state["script"].pop(0) if planner and state["script"] else "I don't know based on the available evidence."
            return self.send_json(200, {"model": body.get("model"), "message": {"role": "assistant", "content": text}, "response": text, "done": True})
        seq = reserve(LEDGER, body.get("model"))
        if seq is None:
            return self.send_json(429, {"error": "the approved allowance for this category is used up"})
        self.forward(raw, seq)

    def forward(self, raw, seq=None):
        started = time.time()
        headers = {"Content-Type": "application/json"}
        if raw is not None:
            headers["Content-Length"] = str(len(raw))
        conn = http.client.HTTPConnection(*UPSTREAM, timeout=600)
        last = b""
        try:
            conn.request(self.command, self.path, raw, headers)
            r = conn.getresponse()
            self.send_response(r.status)
            self.send_header("Content-Type", r.getheader("Content-Type") or "application/json")
            self.send_header("Connection", "close")
            self.close_connection = True
            length = r.getheader("Content-Length")
            if length:
                self.send_header("Content-Length", length)
            self.end_headers()
            tail = bytearray()
            while True:
                chunk = r.read1(65536)
                if not chunk:
                    break
                tail += chunk
                del tail[:-262144]
                self.wfile.write(chunk)
                self.wfile.flush()
            lines = bytes(tail).strip().splitlines()
            last = lines[-1] if lines else b""
        except (BrokenPipeError, ConnectionResetError):
            if seq is not None:
                append(LEDGER, {"event": "cancelled", "n": seq, "ms": round((time.time() - started) * 1000)})
            return
        finally:
            conn.close()
        if seq is not None:
            try:
                v = json.loads(last)
            except ValueError:
                v = {}
            append(LEDGER, {"event": "done", "n": seq, "status": r.status, "ms": round((time.time() - started) * 1000),
                            "prompt_tokens": v.get("prompt_eval_count"), "output_tokens": v.get("eval_count"),
                            "load_ms": round((v.get("load_duration") or 0) / 1e6), "done_reason": v.get("done_reason"),
                            "content": (v.get("message") or {}).get("content"), "thinking_chars": len((v.get("message") or {}).get("thinking") or "")})


if __name__ == "__main__":
    LEDGER, CAPTURE = sys.argv[2], sys.argv[3]
    ThreadingHTTPServer(("127.0.0.1", int(sys.argv[1])), Handler).serve_forever()
