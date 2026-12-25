import hashlib, json, sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import os
LOG = open(os.environ.get("STUB_LOG", "/mnt/work/stub.log"), "a", buffering=1)
MODELS = ["qwen3.5:9b-q4_K_M", "qwen3-embedding:0.6b"]
def vec(t, n=1024):
    out = []
    for i in range(n):
        h = hashlib.sha256(f"{i}:{t}".encode()).digest()
        out.append((h[0] / 255.0) - 0.5)
    return out
class H(BaseHTTPRequestHandler):
    def log_message(self, *a): pass
    def _send(self, obj, code=200):
        b = json.dumps(obj).encode(); self.send_response(code)
        self.send_header("Content-Type", "application/json"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
    def do_GET(self):
        LOG.write(f"GET {self.path}\n")
        if self.path.startswith("/api/tags"):
            self._send({"models": [{"name": m, "model": m, "size": 1, "digest": "stub", "details": {}} for m in MODELS]})
        elif self.path.startswith("/api/ps"):
            self._send({"models": []})
        elif self.path.startswith("/api/version"): self._send({"version": "0.0.0-stub"})
        else: self._send({}, 404)
    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0)); body = json.loads(self.rfile.read(n) or b"{}")
        LOG.write(f"POST {self.path} model={body.get('model')} stream={body.get('stream')}\n")
        if self.path in ("/api/embed", "/api/embeddings"):
            inp = body.get("input", body.get("prompt", ""))
            if isinstance(inp, str): inp = [inp]
            if self.path == "/api/embeddings": return self._send({"embedding": vec(inp[0])})
            return self._send({"model": body.get("model"), "embeddings": [vec(t) for t in inp]})
        if self.path == "/api/show": return self._send({"details": {}, "capabilities": ["completion"], "model_info": {}})
        if self.path in ("/api/chat", "/api/generate"):
            msg = "SCRIPTED-STUB: no model was used. I do not know."
            chunk = {"model": body.get("model"), "created_at": "2026-01-01T00:00:00Z", "done": True, "done_reason": "stop",
                     "total_duration": 1, "eval_count": 5, "prompt_eval_count": 5}
            if self.path == "/api/chat": chunk["message"] = {"role": "assistant", "content": msg}
            else: chunk["response"] = msg
            if body.get("stream", True):
                b = (json.dumps(chunk) + "\n").encode(); self.send_response(200)
                self.send_header("Content-Type", "application/x-ndjson"); self.send_header("Content-Length", str(len(b))); self.end_headers(); self.wfile.write(b)
            else: self._send(chunk)
            return
        self._send({}, 404)
ThreadingHTTPServer((os.environ.get("STUB_HOST", "127.0.0.1"), int(os.environ.get("STUB_PORT", "18434"))), H).serve_forever()
