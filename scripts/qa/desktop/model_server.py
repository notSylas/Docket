"""Stand-in model server: chat replies are SCRIPTED here; only embedding requests go to the local Ollama (no generation).
The suite holds the shared GPU lock for as long as a session runs, so requests never wait inside the product.

A reply is derived from the request (the question asked and the citation tags the real worker retrieved), so retrieval and
citation resolution are real while answer wording is not evidence about any model."""
import json
import re
import threading
import time
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

OLLAMA = "http://127.0.0.1:11434"
EMBED_MODEL = "qwen3-embedding:0.6b"
ABSTAIN = "I don't have enough information in the provided documents to answer that."


class State:
    def __init__(self, log):
        self.log, self.slow_s, self.fail = open(log, "a", buffering=1), 25.0, False
        self.chats, self.previous = 0, ""
        # A list of names makes this the server of a machine with only those installed; None asks the real one.
        self.installed = None


def scripted(state, body):
    messages = body.get("messages") or [{"role": "system", "content": body.get("system", "")}, {"role": "user", "content": body.get("prompt", "")}]
    system = " ".join(m.get("content", "") for m in messages if m.get("role") == "system")
    user = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
    state.log.write(json.dumps({"format": body.get("format") is not None, "tail": user[-4000:]}) + "\n")
    schema = body.get("format")
    if isinstance(schema, dict) and "goal" in schema.get("properties", {}):
        # The service's reading of the request. A follow-up is made to stand alone from the previous question, as a model would.
        said = user.strip()
        follow = re.match(r"(?i)^(?:and|what about)\s+(?:the\s+)?(.+?)\?*$", said)
        question = f"What is {follow.group(1)}?" if follow and state.previous else said
        state.previous = question
        return json.dumps({"gist": "a question about the documents", "goal": "ask_documents", "item": "", "property": "",
                           "replaces": False, "text": question, "value": ""})
    if schema is not None:
        return '{"operation": "none"}'  # the stand-in makes no table plan; the worker answers from passages
    asked = re.findall(r"(?im)^question\s*:\s*(.+)$", user)
    q = (asked[-1] if asked else user[-300:]).lower()
    if "slowly" in q:
        time.sleep(state.slow_s)
    if "zeppelin" in q:
        return ABSTAIN
    # The first retrieved chunk that shares the most words with the question: quote its best line and cite its tag.
    # Earlier content words of the question weigh more, so its subject outranks a name it merely mentions.
    content = [w for w in re.findall(r"[a-z]{4,}", q) if w not in ("what", "when", "does", "long", "slowly")]
    words = {w: len(content) - i for i, w in reversed(list(enumerate(content)))}
    best = (0, "", "")
    for block in re.split(r"(?m)^(?=\[[^\]\n]*#[^\]\n]*\]\s*$|\[[^\]\n]*#chk_[0-9a-f]+[^\]\n]*\])", user):
        tag = re.match(r"(\[[^\]\n]*#[^\]\n]*\])", block)
        if not tag:
            continue
        for line in re.split(r"\n|(?<=\.) (?=[A-Z])", block[tag.end():]):
            if line.startswith("Question:"):
                break
            if line.startswith(("Section:", "Location:", "citation_label")) or not line.strip():
                continue
            score = sum(words.get(w, 0) for w in set(re.findall(r"[a-z]{4,}", line.lower())))
            if score > best[0]:
                best = (score, line.strip()[:240], tag.group(1))
    return f"{best[1]} {best[2]}" if best[2] else ABSTAIN


def serve(state):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def _send(self, data, code=200):
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):
            if state.installed is not None and self.path == "/api/tags":
                return self._send(json.dumps({"models": [{"name": n, "size": 5_000_000_000} for n in state.installed]}).encode())
            with urllib.request.urlopen(OLLAMA + self.path, timeout=20) as r:
                self._send(r.read())

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0)))
            body = json.loads(raw or b"{}")
            if state.installed is not None and self.path == "/api/show":
                name = body.get("model") or body.get("name")
                if name not in state.installed:
                    return self._send(b'{"error":"model not found"}', 404)
                kinds = ["embedding"] if "embed" in name else ["completion", "tools"]
                return self._send(json.dumps({"capabilities": kinds, "details": {"family": "qa"}}).encode())
            if state.installed is not None and body.get("model") not in state.installed:
                return self._send(b'{"error":"model not found"}', 404)
            if self.path in ("/api/embed", "/api/embeddings", "/api/show"):
                if self.path != "/api/show" and body.get("model") != EMBED_MODEL:
                    return self._send(b"{}", 400)
                body["keep_alive"] = "2m"
                req = urllib.request.Request(OLLAMA + self.path, json.dumps(body).encode(), {"Content-Type": "application/json"})
                with urllib.request.urlopen(req, timeout=120) as r:
                    return self._send(r.read())
            if self.path not in ("/api/chat", "/api/generate"):
                return self._send(b"{}", 404)
            if state.fail:
                return self._send(b'{"error":"scripted failure"}', 400)
            state.chats += 1
            text = scripted(state, body)
            out = {"model": body.get("model"), "created_at": "2026-01-01T00:00:00Z", "done": True, "done_reason": "stop",
                   "total_duration": 1, "eval_count": 5, "prompt_eval_count": 5}
            out.update({"message": {"role": "assistant", "content": text}} if self.path == "/api/chat" else {"response": text})
            try:
                self._send((json.dumps(out) + "\n").encode())
            except (BrokenPipeError, ConnectionResetError):
                pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server
