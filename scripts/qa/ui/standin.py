"""Stand-ins on 127.0.0.1: a scripted model server and Google's token and Gmail endpoints with made-up mail.

No model is run. Embeddings are a bag of hashed words, so related text is close; chat replies are chosen from the request
by the rules below, so they say nothing about how a real model answers."""
import base64
import hashlib
import json
import math
import re
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

GEN_MODEL = "qwen3.5:9b-q4_K_M"
EMBED_MODEL = "qwen3-embedding:0.6b"
ABSTAIN = "I don't have enough information in the provided documents to answer that."


class State:
    def __init__(self, log):
        self.log = open(log, "a", buffering=1)
        self.installed = [GEN_MODEL, EMBED_MODEL]
        self.chats = 0
        self.slow_s = 6.0
        self.google = {"challenge": "", "access": "", "issued": 0, "revoked": [], "seen": [], "searched": []}


def b64(text):
    return base64.urlsafe_b64encode(text.encode()).decode().rstrip("=")


def message(mid, tid, sender, day, subject, body):
    ms = 1_796_126_400_000 + (day - 1) * 86_400_000
    headers = [{"name": "From", "value": sender}, {"name": "Subject", "value": subject}, {"name": "To", "value": "me@test.example"}]
    return {"id": mid, "threadId": tid, "labelIds": ["INBOX", "UNREAD"], "internalDate": str(ms),
            "payload": {"mimeType": "text/plain", "headers": headers, "body": {"size": len(body), "data": b64(body)}}}


THREADS = [
    ("t200", [message("m201", "t200", "Accounts <billing@northwind.example>", 22, "Invoice NW-4417 is due",
                      "Hello,\n\nInvoice NW-4417 for GBP 1,240.00 is due on Monday 4 January 2027. Please send us the purchase "
                      "order number before then.\n\nThank you.")]),
    ("t300", [message("m301", "t300", "Meera Iyer <meera@harbour.example>", 26, "Lease renewal - action needed",
                      "Hi, the lease for 4 Harbour Road ends on 31 January. I need your decision on renewal by 8 January.")]),
]


def vector(text):
    out = [0.0] * 768
    for word in re.findall(r"[a-z0-9]{3,}", text.lower()):
        out[int.from_bytes(hashlib.sha256(word.encode()).digest()[:4], "big") % 768] += 1.0
    norm = math.sqrt(sum(v * v for v in out))
    return [v / norm for v in out] if norm else [1.0] + [0.0] * 767


def passages(user):
    """(tag, line) for every line of every tagged passage in the prompt."""
    for block in re.split(r"(?m)^(?=\[[^\]\n]*#[^\]\n]*\])", user):
        tag = re.match(r"(\[[^\]\n]*#[^\]\n]*\])", block)
        if not tag:
            continue
        for line in re.split(r"\n|(?<=\.) (?=[A-Z])", block[tag.end():]):
            if line.startswith("Question:"):
                break
            if line.strip() and not line.startswith(("Section:", "Location:", "citation_label", "#")):
                yield tag.group(1), line.strip()[:260]


def reply(state, body):
    messages = body.get("messages") or [{"role": "system", "content": body.get("system", "")},
                                        {"role": "user", "content": body.get("prompt", "")}]
    user = next((m.get("content", "") for m in reversed(messages) if m.get("role") == "user"), "")
    system = " ".join(m.get("content", "") for m in messages if m.get("role") == "system")
    schema = body.get("format")
    state.log.write(json.dumps({"format": schema, "system": system[:600], "user": user[-3000:]}) + "\n")
    properties = schema.get("properties", {}) if isinstance(schema, dict) else {}
    if "goal" in properties:
        said = user.strip().splitlines()[-1] if user.strip() else ""
        return json.dumps({"gist": "a question about the documents", "goal": "ask_documents", "item": "", "property": "",
                           "replaces": False, "text": said, "value": ""})
    if schema is not None:
        return '{"operation": "none"}'
    asked = re.findall(r"(?im)^\s*question\s*:\s*(.+)$", user)
    q = (asked[-1] if asked else user[-300:]).lower()
    if "slowly" in q:
        time.sleep(state.slow_s)
    if "zeppelin" in q:
        return ABSTAIN
    lines = list(passages(user))
    if "over a year" in q:
        # A figure worked out by the "model" and printed in no file: the checks must not pass it as verified.
        for tag, line in lines:
            found = re.search(r"(\d+)\s*days", line)
            if found:
                days = int(found.group(1))
                return f"Twelve payments of {days} days come to {days * 12} days over a year {tag}."
    content = [w for w in re.findall(r"[a-z]{4,}", q) if w not in ("what", "when", "does", "long", "slowly")]
    weight = {w: len(content) - i for i, w in reversed(list(enumerate(content)))}
    best = (0, "", "")
    for tag, line in lines:
        score = sum(weight.get(w, 0) for w in set(re.findall(r"[a-z]{4,}", line.lower())))
        if score > best[0]:
            best = (score, line, tag)
    return f"{best[1]} {best[2]}" if best[2] else ABSTAIN


def serve(state, port):
    google = state.google

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, status, value):
            data = json.dumps(value).encode() + b"\n"
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass

        def do_POST(self):
            raw = self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()
            if self.path.startswith("/api/"):
                return self.model(json.loads(raw or "{}"))
            form = dict(urllib.parse.parse_qsl(raw))
            google["seen"].append("POST " + self.path)
            if self.path == "/revoke":
                google["revoked"].append(form.get("token"))
                return self.send(200, {})
            digest = b64_digest(form.get("code_verifier", ""))
            if self.path != "/token" or form.get("code") != "good-code" or digest != google["challenge"]:
                return self.send(400, {"error": "invalid_grant"})
            google["issued"] += 1
            google["access"] = f"access-{google['issued']}"
            self.send(200, {"access_token": google["access"], "refresh_token": f"refresh-{google['issued']}", "expires_in": 3599,
                            "scope": "https://www.googleapis.com/auth/gmail.readonly", "token_type": "Bearer"})

        def model(self, body):
            name = body.get("model") or body.get("name")
            if name not in state.installed:
                return self.send(404, {"error": f"model '{name}' not found"})
            if self.path == "/api/show":
                kinds = ["embedding"] if "embed" in name else ["completion", "tools"]
                return self.send(200, {"capabilities": kinds, "details": {"family": "qa"}})
            if self.path == "/api/embed":
                texts = body["input"] if isinstance(body["input"], list) else [body["input"]]
                return self.send(200, {"model": name, "embeddings": [vector(t) for t in texts]})
            if self.path not in ("/api/chat", "/api/generate"):
                return self.send(404, {"error": "no such route"})
            state.chats += 1
            text = reply(state, body)
            out = {"model": name, "created_at": "2026-01-01T00:00:00Z", "done": True, "done_reason": "stop",
                   "total_duration": 1, "eval_count": 5, "prompt_eval_count": 5}
            out.update({"message": {"role": "assistant", "content": text}} if self.path == "/api/chat" else {"response": text})
            self.send(200, out)

        def do_GET(self):
            if self.path == "/api/tags":
                return self.send(200, {"models": [{"name": n, "size": 5_000_000_000} for n in state.installed]})
            if self.path in ("/api/version", "/api/ps"):
                return self.send(200, {"version": "0.0.0", "models": []})
            url = urllib.parse.urlsplit(self.path)
            query = dict(urllib.parse.parse_qsl(url.query))
            google["seen"].append("GET " + self.path)
            if self.headers.get("authorization") != "Bearer " + google["access"]:
                return self.send(401, {"error": {"code": 401, "errors": [{"reason": "authError"}]}})
            path = url.path.removeprefix("/gmail/v1/users/me")
            if path == "/profile":
                return self.send(200, {"emailAddress": "me@test.example"})
            if path == "/threads":
                google["searched"].append(query.get("q", ""))
                return self.send(200, {"threads": [{"id": t} for t, _ in THREADS], "resultSizeEstimate": len(THREADS)})
            for t, messages in THREADS:
                if path == f"/threads/{t}":
                    return self.send(200, {"id": t, "messages": messages})
                for m in messages:
                    if path == f"/messages/{m['id']}":
                        return self.send(200, m)
            self.send(404, {"error": {"code": 404, "errors": [{"reason": "notFound"}]}})

    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return server


def b64_digest(text):
    return base64.urlsafe_b64encode(hashlib.sha256(text.encode()).digest()).decode().rstrip("=")
