"""Model manager: local reuse, confirmation-gated and resumable downloads against a local fixture server, checksums."""
import hashlib
import http.server
import json
import threading

import pytest
from typer.testing import CliRunner

from docket.inference.models import manager
from docket.core import config
from docket.inference.models.inventory_data import COMPONENTS
from docket.interfaces.cli import models_cmd

PAYLOAD = bytes(range(256)) * 4096  # 1 MiB


class Handler(http.server.BaseHTTPRequestHandler):
    requests: list = []
    cut_after = None  # send only this many bytes of the body, then close

    def do_GET(self):
        type(self).requests.append((self.path, self.headers.get("Range")))
        if self.path == "/api/tags":
            body = json.dumps({"models": [{"name": "m:1", "digest": "d" * 64}]}).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return
        start = int(self.headers["Range"].split("=")[1].rstrip("-")) if self.headers.get("Range") else 0
        body = PAYLOAD[start:]
        self.send_response(206 if start else 200)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body[: self.cut_after] if self.cut_after else body)

    def do_POST(self):
        type(self).requests.append((self.path, None))
        self.rfile.read(int(self.headers["Content-Length"]))
        self.send_response(200)
        self.end_headers()
        for line in ({"status": "pulling", "total": 10, "completed": 10}, {"status": "success"}):
            self.wfile.write((json.dumps(line) + "\n").encode())

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    Handler.requests, Handler.cut_after = [], None
    httpd = http.server.ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=httpd.serve_forever, daemon=True).start()
    yield f"http://127.0.0.1:{httpd.server_port}"
    httpd.shutdown()


def component(url, sha=None, refs=None):
    return dict(id="fx", title="fixture", kind="files", profile="documents", root="hf", required=True, license="UNKNOWN",
                license_source="", source="fixture", revision="r1", note="", refs=refs or {},
                files=[dict(path="hub/fx/snapshots/r1/w.bin", size=len(PAYLOAD),
                            sha256=sha or hashlib.sha256(PAYLOAD).hexdigest(), url=url)])


def env_for(tmp_path, **extra):
    return {"DOCKET_PREFIX": str(tmp_path / "p"), "DOCKET_MODEL_NO_DEFAULT_SOURCES": "1", **extra}


def target(tmp_path):
    return tmp_path / "p/models/hf/hub/fx/snapshots/r1/w.bin"


def test_interrupted_download_keeps_the_part_and_resumes_then_writes_the_ref(tmp_path, server):
    env = env_for(tmp_path)
    chosen = [component(server + "/w.bin", refs={"hub/fx/refs/main": "r1"})]
    Handler.cut_after = 300_000
    plan = manager.plan(chosen, env)
    assert plan["needs_confirmation"] and plan["download_bytes"] == len(PAYLOAD)
    assert not manager.install(chosen, plan, env)["ok"]
    part = target(tmp_path).with_name("w.bin.part")
    assert part.stat().st_size == 300_000 and not target(tmp_path).exists()
    assert manager.component_report(chosen[0], manager.Roots(env))["status"] == "partial"
    Handler.cut_after = None
    assert manager.install(chosen, manager.plan(chosen, env), env)["ok"]
    assert Handler.requests[-1] == ("/w.bin", "bytes=300000-")
    assert target(tmp_path).read_bytes() == PAYLOAD and not part.exists()
    assert (tmp_path / "p/models/hf/hub/fx/refs/main").read_text() == "r1"
    assert manager.component_report(chosen[0], manager.Roots(env), verify=True)["status"] == "installed"


def test_wrong_checksum_is_discarded(tmp_path, server):
    env = env_for(tmp_path)
    chosen = [component(server + "/w.bin", sha="0" * 64)]
    result = manager.install(chosen, manager.plan(chosen, env), env)
    assert not result["ok"] and "checksum mismatch" in result["failed"][0]["error"]
    assert not target(tmp_path).exists() and not target(tmp_path).with_name("w.bin.part").exists()


def test_local_copy_is_reused_before_any_download_in_any_layout(tmp_path, server):
    source = tmp_path / "usb/some/where"
    source.mkdir(parents=True)
    (source / "w.bin").write_bytes(PAYLOAD)
    env = env_for(tmp_path, DOCKET_MODEL_SOURCES=str(tmp_path / "usb"))
    chosen = [component(server + "/w.bin")]
    plan = manager.plan(chosen, env)
    assert [i["action"] for i in plan["items"]] == ["copy"] and not plan["needs_confirmation"]
    assert manager.install(chosen, plan, env)["ok"] and not Handler.requests
    assert [i["action"] for i in manager.plan(chosen, env)["items"]] == ["present"]


def test_from_is_offline_and_a_corrupt_copy_is_not_used(tmp_path, server):
    (tmp_path / "usb").mkdir()
    (tmp_path / "usb/w.bin").write_bytes(b"x" * len(PAYLOAD))
    chosen = [component(server + "/w.bin")]
    plan = manager.plan(chosen, env_for(tmp_path), from_dirs=[str(tmp_path / "usb")])
    assert [i["action"] for i in plan["items"]] == ["unavailable"] and plan["download_bytes"] == 0
    assert not manager.install(chosen, plan, env_for(tmp_path))["ok"] and not Handler.requests


def test_verify_finds_a_same_size_corruption(tmp_path):
    target(tmp_path).parent.mkdir(parents=True)
    target(tmp_path).write_bytes(b"x" * len(PAYLOAD))
    roots = manager.Roots(env_for(tmp_path))
    assert manager.component_report(component(None), roots)["status"] == "installed"
    assert manager.component_report(component(None), roots, verify=True)["status"] == "corrupt"


def test_cli_downloads_nothing_without_confirmation(tmp_path, server, monkeypatch):
    for key, value in env_for(tmp_path).items():
        monkeypatch.setenv(key, value)
    monkeypatch.setattr(manager, "COMPONENTS", [component(server + "/w.bin")])
    runner = CliRunner()
    refused = runner.invoke(models_cmd.app, ["install", "--profile", "documents", "--json"])
    events = [json.loads(line) for line in refused.stdout.splitlines() if line.startswith("{")]
    assert refused.exit_code == 2 and events[-1]["needs_confirmation"] and not Handler.requests
    done = runner.invoke(models_cmd.app, ["install", "--profile", "documents", "--json", "--yes"])
    events = [json.loads(line) for line in done.stdout.splitlines() if line.startswith("{")]
    assert done.exit_code == 0 and events[-1] == {"event": "result", "schema": 1, "ok": True, "failed": []}
    assert target(tmp_path).read_bytes() == PAYLOAD


def test_ollama_model_is_pulled_through_the_local_server_only(tmp_path, server):
    model = dict(id="o", title="o", kind="ollama", profile="core", root="ollama", required=True,
                 setting="DOCKET_GEN_MODEL", license="UNKNOWN", license_source="", source="x", revision="x", note="")
    env = env_for(tmp_path, OLLAMA_HOST=server, DOCKET_GEN_MODEL="m:2")
    plan = manager.plan([model], env)
    assert plan["needs_confirmation"] and plan["items"][0]["action"] == "pull"
    assert manager.install([model], plan, env)["ok"] and ("/api/pull", None) in Handler.requests
    remote = manager.plan([model], env_for(tmp_path, OLLAMA_HOST="http://192.0.2.9:11434"))
    assert remote["items"][0]["action"] == "unavailable"


def test_the_model_rows_follow_the_configured_models(tmp_path):
    rows = [c for c in COMPONENTS if c["kind"] == "ollama"]
    assert [c["setting"] for c in rows] == ["DOCKET_GEN_MODEL", "DOCKET_EMBED_MODEL"]
    assert not any("name" in c or "digest" in c for c in rows), "no model is fixed in the inventory"
    saved = tmp_path / "provider.env"
    saved.write_text("DOCKET_GEN_MODEL=saved-model\n")
    env = env_for(tmp_path, DOCKET_CONFIG_FILE=str(saved), DOCKET_EMBED_MODEL="other-embed:1b")
    server = ({"saved-model:latest": "abc"}, "")
    answer, search = [manager.component_report(c, manager.Roots(env), server=server) for c in rows]
    assert (answer["name"], answer["status"]) == ("saved-model", "installed")
    assert (search["name"], search["note"]) == ("other-embed:1b", "ollama pull other-embed:1b")
    assert [i["name"] for i in manager.plan(rows, env, server=server)["items"]] == ["saved-model", "other-embed:1b"]
    assert manager.model_name(rows[0], env_for(tmp_path)) == config.DEFAULT_GEN_MODEL


def test_shipped_inventory_is_complete_and_honest():
    for c in COMPONENTS:
        assert c["license"] and c["revision"] and c["source"], c["id"]
        for f in c.get("files", []):
            assert len(f["sha256"]) == 64 and f["size"] > 0, f["path"]
            assert f["url"] is None or f["url"].startswith("https://"), f["path"]
    ids = {c["id"] for c in COMPONENTS}
    assert all(i in ids or i.startswith("voice-") for _, _, needs, _ in manager.FEATURES for i in needs)
