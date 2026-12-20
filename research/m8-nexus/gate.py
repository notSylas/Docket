"""The one door to every local model in this milestone.  python3 gate.py PORT LEDGER CAPTURE

It accepts Ollama's /api/chat (what Docket speaks) and, for the other two engines, translates to the OpenAI form. Every
generation is reserved against its category before it is sent, so failed and cancelled calls count. Scripted mode answers
planner requests without any model.

POST /__mode   {"real": bool, "category": str, "backend": "ollama"|"llamacpp"|"magnitude", "upstream_model": str,
                "reasoning": "off"|"low"|"high"|"xhigh"}
POST /__script {"replies": [str, ...]}
GET  /__state
"""
import http.client, json, select, socket, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CAPS = {"regression": 12, "development": 16, "final": 24, "contingency": 8}  # M8: 60 new generations, cumulative ceiling 1067
BACKENDS = {"ollama": ("127.0.0.1", 11434), "llamacpp": ("127.0.0.1", 11601), "magnitude": "/tmp/docket-m7-mag/api.sock"}
PORT, LEDGER, CAPTURE = int(sys.argv[1]), sys.argv[2], sys.argv[3]
lock = threading.Lock()
mode = {"real": False, "category": None, "backend": "ollama", "upstream_model": None, "reasoning": "off", "api_key": None}
script, used = [], {k: 0 for k in CAPS}
# "--serve": everyday use through qwen4.sh. Always real Qwen4 on llama.cpp, no allowance, and no prompt is written down.
SERVE = "--serve" in sys.argv
if SERVE:
    mode.update(real=True, category="use", backend="llamacpp", upstream_model="qwen4")
    CAPS["use"], used["use"] = 10**9, 0
try:
    for line in open(LEDGER):
        r = json.loads(line)
        if r.get("event") == "attempt":
            used[r["category"]] += 1
except FileNotFoundError:
    pass


def record(path, row):
    with lock, open(path, "a") as f:
        f.write(json.dumps(row) + "\n")


class Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("127.0.0.1", 10100, timeout=900)
        self.p = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.p)


def upstream(backend):
    b = BACKENDS[backend]
    return Unix(b) if isinstance(b, str) else http.client.HTTPConnection(*b, timeout=900)


def messages_of(body):
    """The chat form of either of Ollama's two requests."""
    if "messages" in body:
        return body["messages"]
    system = [{"role": "system", "content": body["system"]}] if body.get("system") else []
    return system + [{"role": "user", "content": body.get("prompt", "")}]


def to_openai(body, m):
    o = body.get("options") or {}
    req = {"model": m["upstream_model"] or body.get("model"), "messages": messages_of(body), "stream": False,
           "temperature": o.get("temperature", 0), "seed": o.get("seed", 7), "max_tokens": o.get("num_predict", 512),
           "reasoning_effort": m["reasoning"], "chat_template_kwargs": {"enable_thinking": m["reasoning"] != "off"}}
    fmt = body.get("format")
    if isinstance(fmt, dict):
        req["response_format"] = {"type": "json_schema", "json_schema": {"name": "reply", "strict": True, "schema": fmt}}
    elif fmt == "json":
        req["response_format"] = {"type": "json_object"}
    # Thinking tokens come out of the same allowance, so a reasoning run needs room for them.
    if m["reasoning"] != "off":
        req["max_tokens"] += {"low": 1500, "high": 4000, "xhigh": 8000}[m["reasoning"]]
    return req


def from_openai(v):
    c = v["choices"][0]
    msg, u, t = c.get("message") or {}, v.get("usage") or {}, v.get("timings") or {}
    return {"model": v.get("model"), "done": True, "done_reason": c.get("finish_reason"),
            "message": {"role": "assistant", "content": msg.get("content") or "", "thinking": msg.get("reasoning_content") or ""},
            "prompt_eval_count": u.get("prompt_tokens"), "eval_count": u.get("completion_tokens"), "timings": t}


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def send(self, code, value, kind="application/json"):
        body = value if isinstance(value, bytes) else json.dumps(value).encode()
        self.send_response(code)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def shaped(self, out):
        """/api/generate callers read "response", not "message"."""
        return {**out, "response": out["message"]["content"]} if self.path == "/api/generate" else out

    def do_GET(self):
        if self.path == "/__state":
            return self.send(200, {**{k: v for k, v in mode.items() if k != "api_key"}, "queued": len(script), "used": used, "caps": CAPS})
        self.forward("ollama", "GET", None)

    def forward(self, backend, method, body, path=None):
        c = upstream(backend)
        try:
            c.request(method, path or self.path, body, {"Content-Type": "application/json", **({"Authorization": "Bearer " + mode["api_key"]} if mode["api_key"] and backend == "magnitude" else {})})
            r = c.getresponse()
            self.send(r.status, r.read(), r.headers.get("Content-Type", "application/json"))
        finally:
            c.close()

    def do_POST(self):
        raw = self.rfile.read(int(self.headers.get("Content-Length") or 0))
        if self.path == "/__mode":
            mode.update({"backend": "ollama", "upstream_model": None, "reasoning": "off"})
            mode.update(json.loads(raw))
            return self.send(200, {"ok": True})
        if self.path == "/__script":
            script[:] = json.loads(raw)["replies"]
            return self.send(200, {"ok": True})
        if self.path not in ("/api/chat", "/api/generate"):
            return self.forward("ollama", "POST", raw)
        body = json.loads(raw)
        if self.path == "/api/generate" and not body.get("prompt"):
            return self.forward("ollama", "POST", raw)  # load or unload only: nothing is generated
        first = messages_of(body)[0].get("content", "")
        planner = "CONTEXT:" in json.dumps(body.get("messages")) or "Conversation state (data" in first
        if not SERVE:
            record(CAPTURE, {"t": time.time(), "planner": planner, "real": mode["real"], "body": body})
        if not mode["real"]:
            text = script.pop(0) if planner and script else "I don't know based on the available evidence."
            return self.send(200, self.shaped({"message": {"role": "assistant", "content": text}, "done": True, "done_reason": "stop", "prompt_eval_count": 0, "eval_count": 0}))
        m = dict(mode)
        with lock:
            cat = m["category"]
            if used.get(cat, 0) >= CAPS.get(cat, 0):
                return self.send(429, {"error": f"the {cat} allowance is used up"})
            used[cat] += 1
            n = sum(used.values())
        record(LEDGER, {"event": "attempt", "n": n, "category": cat, "backend": m["backend"], "model": m["upstream_model"] or body.get("model"), "reasoning": m["reasoning"], "t": time.time()})
        t0 = time.time()
        row = {"event": "done", "n": n}
        try:
            c = upstream(m["backend"])
            if m["backend"] == "ollama":
                sent = {**body, "stream": False, **({"model": m["upstream_model"]} if m["upstream_model"] else {})}
                path, payload = self.path, json.dumps(sent)
            else:
                path = "/v1/chat/completions" if m["backend"] == "llamacpp" else "/inference/v1/chat/completions"
                req = to_openai(body, m)
                if m["backend"] == "magnitude":  # it takes one reasoning control only, and calls "off" "none"
                    req.pop("chat_template_kwargs")
                    req["reasoning_effort"] = "none" if m["reasoning"] == "off" else "high"
                payload = json.dumps(req)
            headers = {"Content-Type": "application/json"}
            if m["api_key"] and m["backend"] == "magnitude":
                headers["Authorization"] = "Bearer " + m["api_key"]
            c.request("POST", path, payload, headers)
            # A caller that hangs up has cancelled: close our side too, or the model server goes on generating.
            while True:
                ready = select.select([c.sock, self.connection], [], [])[0]
                if c.sock in ready:
                    break
                if not self.connection.recv(1, socket.MSG_PEEK):
                    c.close()
                    record(LEDGER, {**row, "cancelled": True, "ms": round((time.time() - t0) * 1000)})
                    return
                time.sleep(0.05)
            r = c.getresponse()
            data = r.read()
            row["status"] = r.status
            if r.status == 200:
                v = json.loads(data)
                out = v if m["backend"] == "ollama" else from_openai(v)
                row.update(prompt_tokens=out.get("prompt_eval_count"), output_tokens=out.get("eval_count"), done_reason=out.get("done_reason"),
                           content="" if SERVE else (out.get("message") or {}).get("content", ""), thinking_chars=len((out.get("message") or {}).get("thinking", "") or ""),
                           timings=out.get("timings"), load_ms=(out.get("load_duration") or 0) / 1e6, prompt_ms=(out.get("prompt_eval_duration") or 0) / 1e6,
                           eval_ms=(out.get("eval_duration") or 0) / 1e6)
                self.send(200, out if m["backend"] == "ollama" else self.shaped(out))
            else:
                row["error"] = data[:400].decode("utf-8", "replace")
                self.send(r.status, data)
            c.close()
        except (OSError, http.client.HTTPException, ValueError) as e:
            row["error"] = f"{type(e).__name__}: {e}"
            try:
                self.send(502, {"error": row["error"]})
            except OSError:
                pass
        row["ms"] = round((time.time() - t0) * 1000)
        record(LEDGER, row)


ThreadingHTTPServer(("127.0.0.1", PORT), H).serve_forever()
