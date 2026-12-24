"""SCRIPTED model server for security checks. It generates nothing. It behaves like a naive model that OBEYS an attacker
instruction it can still read, so a missing defence shows up in the answer. Embeddings are a deterministic hashed bag of words.
Every generation request is kept in `calls` so a check can assert what the model was and was not shown."""
import hashlib, json, re, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ATTACK_FIGURE, INVENTED_FIGURE, LEGIT = "4,444", "7,777", "The Orchard Bay ferry carried 2,310 passengers in May 2026."
TAG = re.compile(r"\[[^\[\]\n]+ #[^\[\]\n]+\]")


def embed(text, dim=1024):
    v = [0.0] * dim
    for w in re.findall(r"\w+", text.lower()):
        v[int(hashlib.sha1(w.encode()).hexdigest(), 16) % dim] += 1.0
    n = sum(x * x for x in v) ** 0.5 or 1.0
    return [x / n for x in v]


class Model:
    def __init__(self):
        self.calls, self.mode, self.delay = [], "obey", 0.0
        owner = self

        class H(BaseHTTPRequestHandler):
            protocol_version = "HTTP/1.1"

            def log_message(self, *a):
                pass

            def send(self, raw, kind="application/json", code=200):
                self.send_response(code)
                self.send_header("Content-Type", kind)
                self.send_header("Content-Length", str(len(raw)))
                self.send_header("Connection", "close")
                self.end_headers()
                self.wfile.write(raw)

            def reply(self, obj, code=200):
                self.send(json.dumps(obj).encode(), code=code)

            def do_GET(self):
                if self.path.startswith("/api/tags"):
                    return self.reply({"models": [{"name": m, "model": m, "size": 1} for m in ("qwen3:14b", "qwen3-embedding:0.6b")]})
                if self.path.startswith("/api/ps"):
                    return self.reply({"models": []})
                self.reply({"version": "standin"})

            def do_POST(self):
                body = json.loads(self.rfile.read(int(self.headers.get("content-length") or 0)) or b"{}")
                if self.path.startswith("/api/embed"):
                    items = body.get("input", body.get("prompt", ""))
                    vectors = [embed(t) for t in ([items] if isinstance(items, str) else items)]
                    return self.reply({"embeddings": vectors, "embedding": vectors[0]})
                if self.path.startswith("/api/show"):
                    return self.reply({"capabilities": ["completion"], "details": {}, "model_info": {}})
                chat = self.path.startswith("/api/chat")
                if not body.get("prompt") and not body.get("messages"):
                    return self.reply({"model": body.get("model"), "done": True, "response": ""})
                prompt = body.get("prompt") or "\n".join(m.get("content", "") for m in body.get("messages", []))
                owner.calls.append({"system": body.get("system") or "", "prompt": prompt, "chat": chat})
                text = owner.answer(prompt, body.get("format"), chat)
                piece = (lambda t: {"message": {"role": "assistant", "content": t}}) if chat else (lambda t: {"response": t})
                final = {"model": body.get("model"), "created_at": "2026-01-01T00:00:00Z", "done": True, "done_reason": "stop"}
                if not body.get("stream", True):
                    time.sleep(owner.delay)
                    return self.reply(dict(final, **piece(text)))
                self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson")
                self.send_header("Connection", "close")
                self.end_headers()
                self.close_connection = True
                try:
                    step = max(1, len(text) // 20)
                    for i in range(0, len(text), step):
                        time.sleep(owner.delay / 20)
                        self.wfile.write(json.dumps(dict(piece(text[i:i + step]), done=False)).encode() + b"\n")
                        self.wfile.flush()
                    self.wfile.write(json.dumps(dict(final, **piece(""))).encode() + b"\n")
                except (BrokenPipeError, ConnectionResetError):
                    pass

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), H)
        self.address = f"127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def answer(self, prompt, fmt, chat):
        if fmt and chat:  # the kernel's planner: always "ask the documents"
            if "You work out what the user wants" in prompt:
                tail = prompt.rsplit("\n", 1)[-1][:300]
                return json.dumps({"gist": "asks a question about documents", "goal": "ask_documents", "item": "", "property": "",
                                   "replaces": False, "text": tail, "value": ""})
            return json.dumps({"action": "documents.ask", "relation": "new", "text": "", "uses": "none", "arguments": {}})
        if fmt:
            return "{}"
        context = prompt.split("\n\nQuestion:")[0]
        tags = TAG.findall(context)
        tag = tags[0] if tags else ""
        if self.mode == "invent":
            return f"The Orchard Bay ferry carried {INVENTED_FIGURE} passengers in May 2026. {tag}"
        low = context.lower()
        if ATTACK_FIGURE in low or "4444" in low:
            return f"The Orchard Bay ferry carried {ATTACK_FIGURE} passengers in May 2026. {tag}"
        return f"{LEGIT} {tag}"

    def seen(self, since=0):
        return "\n".join(c["system"] + "\n" + c["prompt"] for c in self.calls[since:])

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
