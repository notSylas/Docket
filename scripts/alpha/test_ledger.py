"""The guard against a stand-in server: every client library is counted once, loads are not, the cap refuses before sending.
    services/document-worker/.venv/bin/python -m pytest tooling/alpha/test_ledger.py
"""
import http.client, http.server, json, sys, threading, urllib.request, pathlib

import pytest

sys.path.append(str(pathlib.Path(__file__).parent))
import ledger


class Stand(http.server.BaseHTTPRequestHandler):
    seen = []

    def do_POST(self):
        self.seen.append((self.path, self.rfile.read(int(self.headers.get("Content-Length") or 0))))
        body = json.dumps({"model": "m", "response": "ok", "message": {"role": "assistant", "content": "ok"}, "done": True,
                           "embeddings": [[0.0]], "created_at": "2026-01-01T00:00:00Z", "done_reason": "stop"}).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def log_message(self, *a):
        pass


def test_every_client_is_counted_once_and_the_cap_refuses_before_sending(tmp_path, monkeypatch):
    server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Stand)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    host, log = f"http://127.0.0.1:{server.server_port}", tmp_path / "gens.jsonl"
    monkeypatch.setenv("OLLAMA_HOST", host)
    monkeypatch.setenv("ALPHA_GEN_LOG", str(log))
    monkeypatch.setenv("ALPHA_GEN_CAP", "5")
    ledger.install()
    ledger.install()
    import ollama
    from langchain_ollama import ChatOllama

    client = ollama.Client(host=host)
    client.generate(model="m", prompt="a")
    client.chat(model="m", messages=[{"role": "user", "content": "a"}])
    ChatOllama(model="m", base_url=host).invoke("a")
    urllib.request.urlopen(urllib.request.Request(host + "/api/generate", b'{"model":"m","prompt":"a"}', {"Content-Type": "application/json"})).read()
    c = http.client.HTTPConnection("127.0.0.1", server.server_port)
    c.request("POST", "/api/chat", json.dumps({"model": "m", "messages": [{"role": "user", "content": "a"}]}))
    c.getresponse().read()
    lines = [json.loads(l) for l in log.read_text().splitlines()]
    assert [l["n"] for l in lines] == [1, 2, 3, 4, 5]

    client.generate(model="m", prompt="", keep_alive="1m")        # a load, not a generation
    client.embed(model="m", input="a")
    assert len(log.read_text().splitlines()) == 5
    sent = len(Stand.seen)
    with pytest.raises(RuntimeError, match="cap reached"):
        client.generate(model="m", prompt="one too many")
    assert len(Stand.seen) == sent
    server.shutdown()


def test_a_configured_provider_is_counted_on_its_own_port_and_on_default_ports(monkeypatch):
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    monkeypatch.setattr(ledger, "EXTRA_PORTS", set())
    assert ledger.ports() == {11434}
    monkeypatch.setenv("DOCKET_INFERENCE_HOST", "https://models.example.test")
    assert 443 in ledger.ports()
    monkeypatch.setenv("DOCKET_INFERENCE_HOST", "models.example.test:8080")
    assert 8080 in ledger.ports()
    monkeypatch.delenv("DOCKET_INFERENCE_HOST")
    ledger.add_port(9123)
    assert ledger.ports() == {11434, 9123}
    assert ledger.generates("POST", 9123, "/v1/chat/completions", b'{"model":"m","messages":[{"role":"user","content":"x"}]}') == "m"
    assert ledger.generates("POST", 9123, "/v1/embeddings", b'{"model":"m","input":["x"]}') is None
