"""Stand-in model server for QA. Generation requests are answered here by a fixed rule and are NEVER forwarded, so no
generation can happen. Embedding requests are forwarded to the local Ollama when `upstream` is set (embeddings are real),
otherwise answered with hashed vectors."""
import hashlib, json, re, threading, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

FORWARD = ("/api/embed", "/api/embeddings", "/api/show", "/api/tags", "/api/ps", "/api/version")


def scripted_answer(prompt):
    """Quote the passage line sharing most words with the question and cite its label."""
    question = (re.findall(r"(?im)^\s*question\s*:\s*(.+)$", prompt) or [prompt[-300:]])[-1]
    words = set(re.findall(r"[a-z0-9]{3,}", question.lower()))
    best, label, current = (0, ""), None, None
    for line in prompt.split("Question:")[0].splitlines():
        head = re.match(r"\s*(\[[^\]\n]+#\w+\])", line)  # "[file.pdf #chk_1a2b]"
        if head:
            current, line = head.group(1), line[head.end():]
        if current and not line.startswith(("Section:", "Location:")):
            for text in re.split(r"(?<=[.!?])\s+", line.strip(" #:-|")):
                score = len(words & set(re.findall(r"[a-z0-9]{3,}", text.lower())))
                if score > best[0]:
                    best, label = (score, text.rstrip(".")[:300]), current
    return f"{best[1]} {label}" if label else "I don't have enough information in the provided documents to answer that."


class Server:
    def __init__(self, upstream="http://127.0.0.1:11434", log=None):
        self.upstream, self.log = upstream, log
        self.generations, self.embeds = 0, 0
        owner = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *a):
                pass

            def reply(self, body, code=200):
                data = body if isinstance(body, bytes) else json.dumps(body).encode()
                self.send_response(code)
                self.send_header("content-type", "application/json")
                self.send_header("content-length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                self.handle_any(None)

            def do_POST(self):
                self.handle_any(self.rfile.read(int(self.headers.get("content-length") or 0)))

            def handle_any(self, raw):
                path = self.path.split("?")[0]
                body = json.loads(raw) if raw else {}
                if path in ("/api/generate", "/api/chat"):
                    return self.generate(path, body)
                if path in FORWARD:
                    if path.startswith("/api/embed"):
                        owner.embeds += 1
                    if owner.upstream:
                        req = urllib.request.Request(owner.upstream + path, data=raw, headers={"content-type": "application/json"})
                        try:
                            with urllib.request.urlopen(req, timeout=120) as r:
                                return self.reply(r.read(), r.status)
                        except Exception as exc:  # noqa: BLE001
                            return self.reply({"error": f"upstream: {type(exc).__name__}"}, 502)
                    return self.stub(path, body)
                self.reply({"error": "not available on the stand-in"}, 404)

            def stub(self, path, body):
                vec = lambda t: [b / 255 - 0.5 for i in range(32) for b in hashlib.sha256(f"{i}:{t}".encode()).digest()]
                if path == "/api/embed":
                    items = body.get("input")
                    return self.reply({"embeddings": [vec(t) for t in ([items] if isinstance(items, str) else items)]})
                if path == "/api/embeddings":
                    return self.reply({"embedding": vec(body.get("prompt", ""))})
                if path == "/api/tags":
                    return self.reply({"models": [{"name": n, "model": n} for n in ("qwen3:14b", "qwen3-embedding:0.6b")]})
                if path == "/api/show":
                    return self.reply({"capabilities": ["completion"], "details": {}, "model_info": {}})
                self.reply({"models": [], "version": "stand-in"})

            def generate(self, path, body):
                if not body.get("prompt") and not body.get("messages"):  # load or unload request
                    return self.reply({"model": body.get("model"), "done": True, "response": ""})
                owner.generations += 1
                prompt = body.get("prompt") or "\n".join(m.get("content", "") for m in body.get("messages", []))
                system = body.get("system") or ""
                text = scripted_answer(prompt)
                if owner.log:
                    with open(owner.log, "a") as f:
                        f.write(json.dumps({"path": path, "system": system[:200], "prompt": prompt, "reply": text}) + "\n")
                final = {"model": body.get("model"), "created_at": "2026-01-01T00:00:00Z", "done": True, "done_reason": "stop",
                         "eval_count": len(text.split()), "prompt_eval_count": len(prompt.split())}
                piece = (lambda t: {"message": {"role": "assistant", "content": t}}) if path == "/api/chat" else (lambda t: {"response": t})
                if body.get("stream", True):
                    lines = [dict(piece(text), model=body.get("model"), created_at=final["created_at"], done=False), dict(final, **piece(""))]
                    return self.reply(("\n".join(map(json.dumps, lines)) + "\n").encode())
                self.reply(dict(final, **piece(text)))

        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.httpd.server_address[1]}"
        threading.Thread(target=self.httpd.serve_forever, daemon=True).start()

    def close(self):
        self.httpd.shutdown()
        self.httpd.server_close()
