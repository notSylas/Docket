"""Model provider settings: endpoint, bearer token, remote-inference policy, the OpenAI-compatible adapter, preflight and reports.

Every server here is a stand-in on 127.0.0.1 started inside the test; no real model is contacted and nothing leaves the machine.
A host that is "remote" is only a name that is refused (or, with the opt-in, reached through an in-process httpx mock transport).
"""
from __future__ import annotations

import http.server
import json
import os
import threading
import types

import httpx
import pytest

import ledger
from docket.core import effective_config as ec
from docket.core import portability
from docket.core.config import Settings
from docket.inference.providers import preflight, provider
from docket.inference.providers.gateway import (
    GenerationRefusedError, InferenceConfigError, InferenceUnavailableError, ModelNotFoundError, OllamaGateway, make_gateway,
)
from docket.inference.providers.openai_compat import OpenAICompatibleGateway
from docket.operations import doctor

TOKEN = "tok-4f9a8c7d2b1e6a53-SECRET"


class Stand:
    """A loopback server that records requests and answers from a table of (method, path) -> (status, body)."""

    def __init__(self, routes):
        self.requests: list[dict] = []
        outer = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _serve(self):
                n = int(self.headers.get("Content-Length") or 0)
                body = self.rfile.read(n) if n else b""
                outer.requests.append({"method": self.command, "path": self.path, "auth": self.headers.get("Authorization"),
                                       "body": json.loads(body) if body else None})
                status, payload = routes.get((self.command, self.path), (404, {"error": "no route"}))
                if callable(payload):
                    payload = payload(outer.requests[-1])
                raw = payload if isinstance(payload, bytes) else json.dumps(payload).encode()
                self.send_response(status)
                self.send_header("Content-Type", "text/event-stream" if isinstance(payload, bytes) else "application/json")
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            do_GET = do_POST = _serve

            def log_message(self, *a):
                pass

        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.url = f"http://127.0.0.1:{self.server.server_port}"

    def close(self):
        self.server.shutdown()
        self.server.server_close()


@pytest.fixture(autouse=True)
def _scratch_ledger(monkeypatch, tmp_path):
    """The environment may install the generation guard at interpreter start (a .pth hook), which would count a request to
    these stand-in servers in the project's real ledger. Every test here writes to a scratch ledger and starts with no
    run-time registered ports."""
    monkeypatch.setenv("ALPHA_GEN_LOG", str(tmp_path / "scratch-ledger.jsonl"))
    monkeypatch.delenv("ALPHA_GEN_CAP", raising=False)
    monkeypatch.setattr(ledger, "EXTRA_PORTS", set())


@pytest.fixture
def stand_factory():
    made: list[Stand] = []

    def make(routes):
        made.append(Stand(routes))
        return made[-1]

    yield make
    for s in made:
        s.close()


@pytest.fixture
def counted(monkeypatch, tmp_path):
    """The project's generation ledger on httpx, for this test only (restored afterwards), writing to a scratch file."""
    log = tmp_path / "gens.jsonl"
    monkeypatch.setenv("ALPHA_GEN_LOG", str(log))
    monkeypatch.delenv("ALPHA_GEN_CAP", raising=False)

    class Sync:
        send = httpx.Client.send

    class Async:
        send = httpx.AsyncClient.send

    ledger._guard_httpx(types.SimpleNamespace(Client=Sync, AsyncClient=Async, RequestNotRead=httpx.RequestNotRead))
    monkeypatch.setattr(httpx.Client, "send", Sync.send)
    monkeypatch.setattr(httpx.AsyncClient, "send", Async.send)
    return lambda: len([l for l in log.read_text().splitlines() if l.strip()]) if log.exists() else 0


def settings(**kw) -> Settings:
    base = dict(gen_model="m-gen", embed_model="m-emb")
    base.update(kw)
    return Settings(**base)


GEN = {"model": "m-gen", "created_at": "2026-01-01T00:00:00Z", "response": "hello", "done": True}
CHAT = {"choices": [{"message": {"role": "assistant", "content": "<think>x</think>hello"}}]}
EMB = {"data": [{"index": 1, "embedding": [0.0, 1.0]}, {"index": 0, "embedding": [1.0, 0.0]}]}


# --- policy: resolve ---------------------------------------------------------------------------------------------------------
def test_default_is_local_ollama_and_default_client_path(monkeypatch):
    monkeypatch.delenv("OLLAMA_HOST", raising=False)
    cfg = provider.resolve(settings(), {})
    assert (cfg.kind, cfg.host, cfg.loopback, cfg.is_default) == ("ollama", "http://127.0.0.1:11434", True, True)


@pytest.mark.parametrize("host", ["127.0.0.1:1234", "http://localhost:11434/", "http://[::1]:80", "http://127.0.0.1:9/v1"])
def test_loopback_hosts_are_allowed_without_opt_in(host):
    assert provider.resolve(settings(inference_host=host), {}).loopback


@pytest.mark.parametrize("host", ["http://models.example.test:11434", "https://api.example.test", "http://10.0.0.5:11434", "http://0.0.0.0:11434"])
def test_remote_host_is_refused_without_opt_in(host):
    with pytest.raises(InferenceConfigError, match="DOCKET_ALLOW_REMOTE_INFERENCE"):
        provider.resolve(settings(inference_host=host), {})
    assert provider.resolve(settings(inference_host=host, allow_remote_inference=True),
                            {provider.ALLOW_INSECURE_REMOTE: "true"}).remote


@pytest.mark.parametrize("host", ["http://models.example.test:11434", "http://10.0.0.5:11434"])
def test_remote_plain_http_needs_its_own_opt_in_and_never_carries_a_token(host):
    """SAF-08: the Python transport matches the Rust one."""
    cfg = settings(inference_host=host, allow_remote_inference=True)
    with pytest.raises(InferenceConfigError, match="not https"):
        provider.resolve(cfg, {})
    with pytest.raises(InferenceConfigError, match="not https"):
        provider.resolve(cfg, {provider.ALLOW_INSECURE_REMOTE: "false"})
    with pytest.raises(InferenceConfigError, match="plain http"):
        provider.resolve(settings(inference_host=host, allow_remote_inference=True, inference_auth_env="T"),
                         {provider.ALLOW_INSECURE_REMOTE: "true", "T": TOKEN})
    assert provider.resolve(settings(inference_host="https://models.example.test", allow_remote_inference=True), {}).remote


def test_ollama_host_environment_is_also_policed():
    with pytest.raises(InferenceConfigError):
        provider.resolve(settings(), {"OLLAMA_HOST": "http://models.example.test:11434"})


def test_credentials_in_the_address_two_token_sources_and_unknown_kind_are_refused():
    with pytest.raises(InferenceConfigError, match="user name"):
        provider.resolve(settings(inference_host="http://u:p@127.0.0.1:1"), {})
    with pytest.raises(InferenceConfigError, match="only one"):
        provider.resolve(settings(inference_auth_env="A", inference_auth_file="/x"), {})
    with pytest.raises(InferenceConfigError, match="inference_provider"):
        provider.resolve(settings(inference_provider="mystery"), {})


def test_token_sources_and_describe_never_contain_the_value(tmp_path):
    f = tmp_path / "token"
    f.write_text(TOKEN + "\n")
    f.chmod(0o600)
    from_env = provider.resolve(settings(inference_host="127.0.0.1:1", inference_auth_env="MY_TOKEN"), {"MY_TOKEN": TOKEN})
    from_file = provider.resolve(settings(inference_host="127.0.0.1:1", inference_auth_file=str(f)), {})
    assert from_env.headers() == from_file.headers() == {"Authorization": f"Bearer {TOKEN}"}
    for cfg in (from_env, from_file):
        assert TOKEN not in json.dumps(cfg.describe()) and TOKEN not in repr(cfg)
    assert not from_file.auth_file_loose()
    f.chmod(0o644)
    assert from_file.auth_file_loose()
    with pytest.raises(InferenceConfigError) as err:
        provider.resolve(settings(inference_host="127.0.0.1:1", inference_auth_env="MY_TOKEN"), {}).headers()
    assert "MY_TOKEN" in str(err.value)


# --- Ollama with a configured host and token ------------------------------------------------------------------------------------
def test_ollama_gateway_sends_the_bearer_token_and_counts_the_generation(stand_factory, counted, monkeypatch):
    stand = stand_factory({("POST", "/api/generate"): (200, GEN), ("POST", "/api/embed"): (200, {"model": "m-emb", "embeddings": [[1.0, 2.0]]})})
    monkeypatch.setenv("DOCKET_INFERENCE_HOST", stand.url)
    monkeypatch.setenv("MY_TOKEN", TOKEN)
    cfg = settings(inference_host=stand.url, inference_auth_env="MY_TOKEN")
    gw = make_gateway(cfg)
    assert isinstance(gw, OllamaGateway)
    assert gw.generate(system="s", prompt="p") == "hello"
    assert stand.requests[-1]["auth"] == f"Bearer {TOKEN}"
    assert counted() == 1
    assert gw.embed_batch(["a"]) == [pytest.approx([0.4472136, 0.8944272])]  # unit length
    assert stand.requests[-1]["auth"] == f"Bearer {TOKEN}"
    assert counted() == 1                      # an embedding is not a generation


def test_ollama_remote_without_opt_in_sends_nothing(stand_factory, counted):
    stand = stand_factory({("POST", "/api/generate"): (200, GEN)})
    gw = OllamaGateway(config=settings(inference_host="http://models.example.test:11434"))
    with pytest.raises(InferenceConfigError):
        gw.generate(system="s", prompt="p")
    with pytest.raises(InferenceConfigError):
        gw.embed_batch(["x"])
    assert stand.requests == [] and counted() == 0


def test_ollama_model_not_found_is_typed(stand_factory):
    stand = stand_factory({("POST", "/api/generate"): (404, {"error": "model 'm-gen' not found"})})
    with pytest.raises(ModelNotFoundError):
        OllamaGateway(config=settings(inference_host=stand.url)).generate(system="s", prompt="p")


def test_ollama_rejected_credentials_do_not_echo_the_token(stand_factory, monkeypatch):
    stand = stand_factory({("POST", "/api/generate"): (401, {"error": "unauthorized"})})
    monkeypatch.setenv("MY_TOKEN", TOKEN)
    with pytest.raises(InferenceUnavailableError) as err:
        OllamaGateway(config=settings(inference_host=stand.url, inference_auth_env="MY_TOKEN")).generate(system="s", prompt="p")
    assert TOKEN not in str(err.value) and TOKEN not in repr(err.value)


@pytest.mark.parametrize("kind", ["ollama", "openai_compatible"])
def test_null_model_is_refused_on_every_provider_path_before_any_request(stand_factory, counted, kind):
    stand = stand_factory({})
    gw = make_gateway(settings(inference_provider=kind, inference_host=stand.url))
    gw.gen_model = "null"
    with pytest.raises(InferenceConfigError):
        gw.generate(system="s", prompt="p")
    for model in ("null", "  none ", "two words"):
        with pytest.raises(InferenceConfigError):
            gw.generate(system="s", prompt="p", model=model)
        with pytest.raises(InferenceConfigError):
            list(gw.generate_stream(system="s", prompt="p", model=model))
        with pytest.raises(InferenceConfigError):
            gw.describe_image(b"\x89PNG", prompt="p", model=model)
    gw.embed_model = "null"
    with pytest.raises(InferenceConfigError):
        gw.embed_batch(["x"])
    with pytest.raises(InferenceConfigError):
        gw.embed("x")
    assert stand.requests == [] and counted() == 0
    with pytest.raises(ValueError):
        Settings(gen_model="null")


# --- OpenAI-compatible adapter --------------------------------------------------------------------------------------------------
def test_openai_generate_embed_auth_options_and_ledger(stand_factory, counted, monkeypatch):
    stand = stand_factory({("POST", "/v1/chat/completions"): (200, CHAT), ("POST", "/v1/embeddings"): (200, EMB)})
    monkeypatch.setenv("DOCKET_INFERENCE_HOST", stand.url)
    monkeypatch.setenv("MY_TOKEN", TOKEN)
    gw = make_gateway(settings(inference_provider="openai_compatible", inference_host=stand.url + "/v1", inference_auth_env="MY_TOKEN"))
    assert isinstance(gw, OpenAICompatibleGateway)
    assert gw.generate(system="sys", prompt="ask", options={"num_predict": 77, "temperature": 0, "num_ctx": 9}, think=False) == "hello"
    sent = stand.requests[-1]
    assert sent["auth"] == f"Bearer {TOKEN}" and sent["path"] == "/v1/chat/completions"
    assert sent["body"]["model"] == "m-gen" and sent["body"]["max_tokens"] == 77 and sent["body"]["temperature"] == 0
    assert sent["body"]["messages"] == [{"role": "system", "content": "sys"}, {"role": "user", "content": "ask"}]
    assert "num_ctx" not in json.dumps(sent["body"]) and "think" not in sent["body"]
    assert counted() == 1
    assert gw.embed_batch(["a", "b"]) == [[1.0, 0.0], [0.0, 1.0]]       # restored to input order
    assert stand.requests[-1]["body"]["input"] == ["a", "b"] and stand.requests[-1]["auth"] == f"Bearer {TOKEN}"
    assert counted() == 1


def test_openai_stream_strips_think_and_is_counted(stand_factory, counted):
    chunks = b"".join(b"data: " + json.dumps({"choices": [{"delta": {"content": c}}]}).encode() + b"\n\n" for c in ["<think>a</think>", "Hel", "lo"])
    stand = stand_factory({("POST", "/v1/chat/completions"): (200, chunks + b"data: [DONE]\n\n")})
    gw = make_gateway(settings(inference_provider="openai_compatible", inference_host=stand.url))
    assert "".join(gw.generate_stream(system="", prompt="p")) == "Hello"
    assert stand.requests[-1]["body"]["stream"] is True and counted() == 1


def test_openai_errors_are_typed_and_requests_still_counted(stand_factory, counted, monkeypatch):
    stand = stand_factory({("POST", "/v1/chat/completions"): (404, {"error": {"message": "The model `m-gen` does not exist", "code": "model_not_found"}}),
                           ("POST", "/v1/embeddings"): (401, {"error": {"message": "bad key"}})})
    gw = make_gateway(settings(inference_provider="openai_compatible", inference_host=stand.url))
    with pytest.raises(ModelNotFoundError):
        gw.generate(system="s", prompt="p")
    with pytest.raises(InferenceUnavailableError, match="rejected the credentials"):
        gw.embed_batch(["x"])
    assert counted() == 1                       # the request was sent, so it is counted
    monkeypatch.setenv("DOCKET_INFERENCE_HOST", stand.url)
    monkeypatch.setenv("ALPHA_GEN_CAP", "1")
    with pytest.raises(GenerationRefusedError):
        gw.generate(system="s", prompt="p")
    assert len(stand.requests) == 2             # the refused call never left


def test_openai_remote_requires_opt_in_and_then_counts_on_default_https_port(counted, monkeypatch):
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        return httpx.Response(200, json=CHAT)

    host = "https://models.example.test"
    monkeypatch.setenv("DOCKET_INFERENCE_HOST", host)
    monkeypatch.setenv("MY_TOKEN", TOKEN)
    client = httpx.Client(transport=httpx.MockTransport(handler))
    refused = OpenAICompatibleGateway(config=settings(inference_provider="openai_compatible", inference_host=host), client=client)
    with pytest.raises(InferenceConfigError):
        refused.generate(system="s", prompt="p")
    assert seen == [] and counted() == 0
    allowed = OpenAICompatibleGateway(config=settings(inference_provider="openai_compatible", inference_host=host, allow_remote_inference=True,
                                                     inference_auth_env="MY_TOKEN"), client=client)
    assert allowed.generate(system="s", prompt="p") == "hello"
    assert seen == [(host + "/v1/chat/completions", f"Bearer {TOKEN}")]
    assert counted() == 1


# --- preflight -------------------------------------------------------------------------------------------------------------------
def test_preflight_lists_models_with_the_auth_header(stand_factory, monkeypatch):
    held = {("GET", "/api/tags"): (200, {"models": [{"name": "m-gen:latest"}, {"name": "m-emb"}]})}
    stand = stand_factory(held)
    env = {"MY_TOKEN": TOKEN}
    cfg = settings(inference_host=stand.url, inference_auth_env="MY_TOKEN")
    report = preflight.check(cfg, environ=env, require_canonical_ledger=False)
    assert report.ok, report.problems
    assert stand.requests[-1]["auth"] == f"Bearer {TOKEN}"
    assert TOKEN not in json.dumps(report.details, default=str)


def test_preflight_openai_models_missing_model_rejected_credentials_and_remote(stand_factory):
    stand = stand_factory({("GET", "/v1/models"): (200, {"data": [{"id": "m-gen"}]})})
    cfg = settings(inference_provider="openai_compatible", inference_host=stand.url)
    codes = {p["code"] for p in preflight.check(cfg, environ={}, require_canonical_ledger=False).problems}
    assert codes == {"model_unavailable"}
    denied = stand_factory({("GET", "/api/tags"): (401, {"error": "no"})})
    problems = preflight.check(settings(inference_host=denied.url, inference_auth_env="MY_TOKEN"), environ={"MY_TOKEN": TOKEN},
                               require_canonical_ledger=False).problems
    assert [p["code"] for p in problems] == ["provider_unreachable"] and TOKEN not in json.dumps(problems) and "401" in problems[0]["message"]
    missing_var = preflight.check(settings(inference_host=denied.url, inference_auth_env="NOPE"), environ={}, require_canonical_ledger=False)
    assert "provider_auth_unusable" in {p["code"] for p in missing_var.problems}
    remote = preflight.check(settings(inference_host="http://models.example.test:1"), environ={}, require_canonical_ledger=False)
    assert "provider_not_allowed" in {p["code"] for p in remote.problems}
    allowed = preflight.check(settings(inference_host="http://models.example.test:1", allow_remote_inference=True), probe=False,
                              environ={provider.ALLOW_INSECURE_REMOTE: "true"}, require_canonical_ledger=False)
    assert allowed.ok and "leave this machine" in allowed.details["leaves_machine"]


def test_redirect_is_not_followed_with_the_token(stand_factory):
    target = stand_factory({("GET", "/api/tags"): (200, {"models": []})})
    hop = stand_factory({("GET", "/api/tags"): (302, b"")})

    class Redirecting(http.server.BaseHTTPRequestHandler):
        pass

    # a server that redirects to the other stand: the probe must fail and the target must see nothing
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), type("H", (Redirecting,), {
        "do_GET": lambda self: (self.send_response(302), self.send_header("Location", target.url + "/api/tags"), self.end_headers()),
        "log_message": lambda *a: None}))
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    try:
        cfg = provider.resolve(settings(inference_host=f"http://127.0.0.1:{srv.server_port}", inference_auth_env="T"), {"T": TOKEN})
        with pytest.raises(OSError):
            provider.list_models(cfg)
    finally:
        srv.shutdown()
        srv.server_close()
    assert target.requests == []


# --- reports ---------------------------------------------------------------------------------------------------------------------
def _report(monkeypatch, **env):
    for k in list(os.environ):
        if k.startswith(("DOCKET_INFERENCE", "DOCKET_ALLOW_REMOTE")):
            monkeypatch.delenv(k)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    return ec.build_report()


def test_config_report_refuses_remote_loudly_and_never_prints_the_token(monkeypatch, tmp_path):
    rep = _report(monkeypatch, DOCKET_INFERENCE_HOST="https://models.example.test", DOCKET_INFERENCE_AUTH_ENV="MY_TOKEN", MY_TOKEN=TOKEN)
    codes = {d["code"] for d in rep["diagnostics"]}
    assert "model_server_not_loopback" in codes and "remote_inference_enabled" not in codes
    assert rep["provider"]["leaves_machine"] and rep["provider"]["document_worker"]["refused"] is None
    rep = _report(monkeypatch, DOCKET_INFERENCE_HOST="https://models.example.test", DOCKET_INFERENCE_AUTH_ENV="MY_TOKEN", MY_TOKEN=TOKEN,
                  DOCKET_ALLOW_REMOTE_INFERENCE="true", DOCKET_INFERENCE_PROVIDER="openai_compatible")
    loud = [d for d in rep["diagnostics"] if d["code"] == "remote_inference_enabled"]
    assert loud and "leave this machine" in loud[0]["message"] and loud[0]["level"] == "warning"
    text = json.dumps(rep, default=str) + ec.render(rep, show_all=True)
    assert TOKEN not in text and "MY_TOKEN" in text and "REMOTE INFERENCE ENABLED" in text
    assert rep["provider"]["document_worker"]["auth"] == {"configured": True, "source": "env:MY_TOKEN", "cleartext_to_remote": False}


def test_config_report_invalid_provider_and_cleartext_token(monkeypatch):
    rep = _report(monkeypatch, DOCKET_INFERENCE_HOST="http://u:p@127.0.0.1:1")
    assert "inference_provider_invalid" in {d["code"] for d in rep["diagnostics"]}
    assert "u:p" not in json.dumps(rep, default=str)
    rep = _report(monkeypatch, DOCKET_INFERENCE_HOST="http://models.example.test", DOCKET_ALLOW_REMOTE_INFERENCE="true",
                  DOCKET_INFERENCE_AUTH_ENV="X")
    assert "clear text" in next(d for d in rep["diagnostics"] if d["code"] == "remote_inference_enabled")["message"]


def test_doctor_shows_remote_inference_and_uses_the_token(stand_factory, tmp_path):
    stand = stand_factory({("GET", "/api/tags"): (200, {"models": [{"name": "m-gen"}, {"name": "m-emb"}]})})
    env = {"MY_TOKEN": TOKEN}
    found = doctor.checks(settings(data_dir=tmp_path, inference_host=stand.url, inference_auth_env="MY_TOKEN"), environment=env)
    by = {c.name: c for c in found}
    assert by["Ollama"].status == "OK" and by["Required models"].status == "OK"
    assert stand.requests[-1]["auth"] == f"Bearer {TOKEN}"
    remote = {c.name: c for c in doctor.checks(settings(data_dir=tmp_path, inference_host="http://models.example.test:1", allow_remote_inference=True),
                                               environment={provider.ALLOW_INSECURE_REMOTE: "true"},
                                               tags_fetcher=lambda url: {"models": [{"name": "m-gen"}, {"name": "m-emb"}]})}
    assert remote["Remote inference"].status == "WARN" and "leave this machine" in remote["Remote inference"].detail
    refused = {c.name: c for c in doctor.checks(settings(data_dir=tmp_path, inference_host="http://models.example.test:1"), environment={})}
    assert refused["Ollama"].status == "BLOCK" and "DOCKET_ALLOW_REMOTE_INFERENCE" in refused["Ollama"].detail


# --- portability findings --------------------------------------------------------------------------------------------------------
def test_portability_reports_linked_environment_editable_target_and_ledger_hook(tmp_path):
    root = tmp_path / "checkout"
    (root / "scripts" / "alpha").mkdir(parents=True)
    (root / "scripts" / "alpha" / "ledger.py").write_text("")
    other = tmp_path / "other"
    (other / "backend" / "src").mkdir(parents=True)
    (other / "venv").mkdir()
    link = root / "venv"
    link.symlink_to(other / "venv")
    site = tmp_path / "site"
    site.mkdir()
    (site / "_editable_impl_docket.pth").write_text(str(other / "backend" / "src") + "\n")
    (site / "hook.pth").write_text(f"import sys; sys.path.append('{other}/app/alpha'); import ledger; ledger.install()\n")
    elsewhere = other / "backend" / "src" / "docket" / "__init__.py"
    found = {f["code"] for f in portability.couplings(root, prefix=link, package_file=elsewhere, site_dirs=[site])}
    assert found == {"venv_symlink_outside_checkout", "editable_install_outside_checkout", "editable_path_outside_checkout", "ledger_hook_outside_checkout"}
    own = root / "src" / "docket" / "__init__.py"
    own.parent.mkdir(parents=True)
    own.write_text("")
    (site / "_editable_impl_docket.pth").write_text(str(root / "src") + "\n")
    (site / "hook.pth").write_text("")
    real = root / ".venv"
    real.mkdir()
    assert portability.couplings(root, prefix=real, package_file=own, site_dirs=[site]) == []
