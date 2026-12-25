"""The shared experimental provider for Qwen4 on llama.cpp, and the one door to local models while measuring.
python3 gate.py PORT LEDGER CAPTURE [--serve]

It accepts Ollama's /api/chat (what Docket speaks) and translates to the OpenAI form for llama.cpp. A caller that hangs
up has cancelled: the upstream connection is closed, so the model server stops generating, and nothing late is delivered.
With --serve it is everyday use: always real, no allowance, no prompt written down. Otherwise every generation is
reserved against its category before it is sent, so failed and cancelled calls count; the allowance is DOCKET_GATE_CAPS
(JSON, category to number) and with none given nothing real can be generated.

POST /__mode   {"real": bool, "category": str, "backend": "ollama"|"llamacpp", "upstream_model": str,
                "reasoning": "off"|"low"|"high"|"xhigh"}
POST /__script {"replies": [str, ...], "worker": [str | {"text": str, "delay": seconds}, ...]}   (planner and other calls, scripted mode only)
GET  /__state
"""
import fcntl, http.client, json, os, select, socket, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

CAPS = json.loads(os.environ.get("DOCKET_GATE_CAPS") or "{}")
BACKENDS = {"ollama": ("127.0.0.1", int(os.environ.get("DOCKET_OLLAMA_PORT", "11434"))), "llamacpp": ("127.0.0.1", int(os.environ.get("DOCKET_LLAMACPP_PORT", "11601")))}
PORT, LEDGER, CAPTURE = int(sys.argv[1]), sys.argv[2], sys.argv[3]
lock = threading.Lock()
mode = {"real": False, "category": None, "backend": "ollama", "upstream_model": None, "reasoning": "off"}
script, worker_script, used = [], [], {k: 0 for k in CAPS}
# "--serve": everyday use through qwen4.sh. Always real Qwen4 on llama.cpp, no allowance, and no prompt is written down.
SERVE = "--serve" in sys.argv
if SERVE:
    mode.update(real=True, category="use", backend="llamacpp", upstream_model="qwen4")
    CAPS["use"], used["use"] = 10**9, 0
def spent():
    """Attempts per category in the ledger, whichever gate process made them."""
    counts = {}
    try:
        with open(LEDGER) as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if r.get("event") == "attempt":
                    counts[r["category"]] = counts.get(r["category"], 0) + 1
    except FileNotFoundError:
        pass
    return counts


used.update(spent())


def reserve(category, row):
    """Takes one call from the allowance and writes it down as one step, under a lock every gate on this ledger shares.
    Returns the attempt number, or None when the allowance is used up."""
    with lock, open(LEDGER + ".lock", "a") as guard:
        fcntl.flock(guard, fcntl.LOCK_EX)
        counts = spent()
        used.update(counts)
        if counts.get(category, 0) >= CAPS.get(category, 0):
            return None
        n = sum(counts.values()) + 1
        with open(LEDGER, "a") as f:
            f.write(json.dumps({"event": "attempt", "n": n, "category": category, **row}) + "\n")
        used[category] = counts.get(category, 0) + 1
        return n


def record(path, row):
    with lock, open(path, "a") as f:
        f.write(json.dumps(row) + "\n")


def upstream(backend):
    return http.client.HTTPConnection(*BACKENDS[backend], timeout=900)


def messages_of(body):
    """The chat form of either of Ollama's two requests."""
    if "messages" in body:
        return body["messages"]
    system = [{"role": "system", "content": body["system"]}] if body.get("system") else []
    return system + [{"role": "user", "content": body.get("prompt", "")}]


def with_images(messages):
    """Ollama puts pictures beside a message's text; the OpenAI form puts them inside its content."""
    return [{"role": x["role"], "content": [{"type": "text", "text": x.get("content", "")}] +
             [{"type": "image_url", "image_url": {"url": "data:image/png;base64," + i}} for i in x["images"]]} if x.get("images") else x for x in messages]


def to_openai(body, m):
    o = body.get("options") or {}
    req = {"model": m["upstream_model"] or body.get("model"), "messages": with_images(messages_of(body)), "stream": False,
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
            return self.send(200, {**mode, "queued": len(script), "used": used, "caps": CAPS})
        self.forward("ollama", "GET", None)

    def forward(self, backend, method, body, path=None):
        c = upstream(backend)
        try:
            c.request(method, path or self.path, body, {"Content-Type": "application/json"})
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
            given = json.loads(raw)
            script[:], worker_script[:] = given.get("replies", []), given.get("worker", [])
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
            queue = script if planner else worker_script
            text = queue.pop(0) if queue else "I don't know based on the available evidence."
            if isinstance(text, dict):
                time.sleep(min(float(text.get("delay", 0)), 30))
                text = text["text"]
            return self.send(200, self.shaped({"message": {"role": "assistant", "content": text}, "done": True, "done_reason": "stop", "prompt_eval_count": 0, "eval_count": 0}))
        m = dict(mode)
        cat = m["category"]
        n = reserve(cat, {"backend": m["backend"], "model": m["upstream_model"] or body.get("model"), "reasoning": m["reasoning"], "t": time.time()})
        if n is None:
            return self.send(429, {"error": f"the {cat} allowance is used up"})
        t0 = time.time()
        row = {"event": "done", "n": n}
        try:
            c = upstream(m["backend"])
            if m["backend"] == "ollama":
                sent = {**body, "stream": False, **({"model": m["upstream_model"]} if m["upstream_model"] else {})}
                path, payload = self.path, json.dumps(sent)
            else:
                path, payload = "/v1/chat/completions", json.dumps(to_openai(body, m))
            c.request("POST", path, payload, {"Content-Type": "application/json"})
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
