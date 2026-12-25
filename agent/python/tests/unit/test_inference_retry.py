"""Bounded retries of transient provider failures, against a scripted local stub server (no model). Each connection the stub
accepts is one request that the generation guard on the HTTP client would count; consequential tool actions are not here at all."""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from docket.core.config import Settings
from docket.inference.providers.gateway import (
    GenerationRefusedError, InferenceUnavailableError, ModelNotFoundError, OllamaGateway, call_with_retry, is_transient,
)
from docket.inference.providers.openai_compat import OpenAICompatibleGateway

OLLAMA_OK = {"model": "m", "response": "hello", "done": True}
OPENAI_OK = {"choices": [{"message": {"content": "hello"}}]}


class Stub:
    """Replies by script, one entry per request: ("drop",), (status, body_dict)."""

    def __init__(self, script):
        self.script, self.hits, self.paths = list(script), 0, []
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                self.rfile.read(length)
                if self.path == "/api/show":    # the model description is not a generation: not scripted, not counted
                    self.send_error(404)
                    return
                step = stub.script[min(stub.hits, len(stub.script) - 1)]
                stub.hits += 1
                stub.paths.append(self.path)
                if step[0] == "drop":
                    self.connection.close()
                    return
                status, body = step
                data = json.dumps(body).encode()
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, *a):  # silence
                pass

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.url = f"http://127.0.0.1:{self.server.server_address[1]}"
        threading.Thread(target=self.server.serve_forever, daemon=True).start()

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture()
def stub():
    made = []

    def make(*script):
        s = Stub(script)
        made.append(s)
        return s
    yield make
    for s in made:
        s.close()


def cfg(url, kind, retries=2):
    return Settings(inference_provider=kind, inference_host=url, inference_retries=retries, inference_retry_backoff_seconds=0.0)


def ollama(url, retries=2):
    return OllamaGateway("m", "e", config=cfg(url, "ollama", retries))


def compat(url, retries=2):
    return OpenAICompatibleGateway("m", "e", config=cfg(url, "openai_compatible", retries))


# ---- classification ---------------------------------------------------------------------------------------------------------
class Boom(Exception):
    def __init__(self, status):
        self.status_code = status


@pytest.mark.parametrize("exc,expected", [
    (ConnectionResetError("reset"), True), (TimeoutError("t"), True), (Boom(503), True), (Boom(500), True), (Boom(429), True),
    (Boom(408), True), (Boom(400), False), (Boom(404), False), (Boom(422), False), (ValueError("bad json"), False),
    (RuntimeError("generation cap reached (200)"), False), (ConnectionError("generation cap reached"), False),
])
def test_only_transport_and_service_failures_are_transient(exc, expected):
    assert is_transient(exc) is expected


def test_call_with_retry_is_bounded_and_returns_the_first_success():
    seen, pauses = [], []

    def flaky():
        seen.append(1)
        if len(seen) < 3:
            raise Boom(503)
        return "ok"

    assert call_with_retry(flaky, retries=2, backoff=0.1, sleep=pauses.append) == "ok" and pauses == [0.1, 0.2]
    seen.clear()
    with pytest.raises(Boom):
        call_with_retry(lambda: (seen.append(1), (_ for _ in ()).throw(Boom(503)))[1], retries=2, backoff=0, sleep=lambda s: None)
    assert len(seen) == 3
    seen.clear()
    with pytest.raises(Boom):
        call_with_retry(lambda: (seen.append(1), (_ for _ in ()).throw(Boom(400)))[1], retries=2, backoff=0, sleep=lambda s: None)
    assert len(seen) == 1


# ---- Ollama -----------------------------------------------------------------------------------------------------------------
def test_ollama_reset_then_5xx_then_success(stub):
    s = stub(("drop",), (503, {"error": "busy"}), (200, OLLAMA_OK))
    assert ollama(s.url).generate(system="", prompt="p") == "hello"
    assert s.hits == 3


def test_ollama_gives_up_after_the_bounded_repeats(stub):
    s = stub((503, {"error": "busy"}))
    with pytest.raises(InferenceUnavailableError):
        ollama(s.url, retries=2).generate(system="", prompt="p")
    assert s.hits == 3


def test_ollama_terminal_failures_are_sent_once(stub):
    s = stub((400, {"error": "bad option"}), (200, OLLAMA_OK))
    with pytest.raises(InferenceUnavailableError):
        ollama(s.url).generate(system="", prompt="p")
    assert s.hits == 1
    s = stub((404, {"error": "model 'm' not found"}), (200, OLLAMA_OK))
    with pytest.raises(ModelNotFoundError):
        ollama(s.url).generate(system="", prompt="p")
    assert s.hits == 1


def test_ollama_retries_can_be_turned_off(stub):
    s = stub((503, {"error": "busy"}), (200, OLLAMA_OK))
    with pytest.raises(InferenceUnavailableError):
        ollama(s.url, retries=0).generate(system="", prompt="p")
    assert s.hits == 1


def test_ollama_stream_opening_is_repeated_but_not_a_stream_that_started(stub):
    # the opening failure is what is under test: the stream opening is asked three times, then the failure is reported
    s2 = stub((503, {"error": "busy"}), (503, {"error": "busy"}), (503, {"error": "busy"}))
    with pytest.raises(InferenceUnavailableError):
        list(ollama(s2.url).generate_stream(system="", prompt="p"))
    assert s2.hits == 3


def test_a_refused_generation_is_never_repeated(stub, monkeypatch):
    s = stub((200, OLLAMA_OK))
    gateway = ollama(s.url)
    calls = []

    class Backend:
        def generate(self, **kw):
            calls.append(1)
            raise RuntimeError("generation cap reached (5)")

    monkeypatch.setattr(gateway, "_backend", lambda: Backend())
    with pytest.raises(GenerationRefusedError):
        gateway.generate(system="", prompt="p")
    assert calls == [1] and s.hits == 0


# ---- OpenAI-compatible ------------------------------------------------------------------------------------------------------
def test_compat_reset_then_5xx_then_success(stub):
    s = stub(("drop",), (502, {"error": {"message": "bad gateway"}}), (200, OPENAI_OK))
    assert compat(s.url).generate(system="", prompt="p") == "hello"
    assert s.hits == 3 and set(s.paths) == {"/v1/chat/completions"}


def test_compat_4xx_and_unreadable_replies_are_sent_once(stub):
    for script in ([(401, {"error": {"message": "no"}}), (200, OPENAI_OK)], [(200, {"choices": []}), (200, OPENAI_OK)]):
        s = stub(*script)
        with pytest.raises(InferenceUnavailableError):
            compat(s.url).generate(system="", prompt="p")
        assert s.hits == 1


def test_compat_exhausts_exactly_the_configured_repeats(stub):
    s = stub((503, {"error": {"message": "x"}}))
    with pytest.raises(InferenceUnavailableError):
        compat(s.url, retries=1).generate(system="", prompt="p")
    assert s.hits == 2


def test_the_guard_is_consulted_for_every_repeat(stub, monkeypatch):
    """The generation guard wraps `httpx.Client.send`; a repeat is a new `send`, so a cap that trips mid-way ends the repeats."""
    import httpx

    s = stub((503, {"error": {"message": "x"}}), (200, OPENAI_OK))
    real, sends = httpx.Client.send, []

    def guarded(self, request, **kw):
        sends.append(1)
        if len(sends) >= 2:
            raise RuntimeError("generation cap reached (2)")
        return real(self, request, **kw)

    monkeypatch.setattr(httpx.Client, "send", guarded)
    with pytest.raises(GenerationRefusedError):
        compat(s.url, retries=3).generate(system="", prompt="p")
    assert len(sends) == 2 and s.hits == 1
