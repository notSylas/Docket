"""The settings file (provider.env) and capability-based reasoning, with stand-ins only."""

import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from docket.core.config import Settings, effective_env, provider_file
from docket.inference.providers import capabilities, gateway, provider

ROOT = Path(__file__).resolve().parents[4]


def saved(tmp_path, monkeypatch, text):
    path = tmp_path / "provider.env"
    path.write_text(text)
    monkeypatch.setenv("DOCKET_CONFIG_FILE", str(path))
    for name in ("DOCKET_GEN_MODEL", "DOCKET_EMBED_MODEL", "DOCKET_REASONING", "OLLAMA_HOST", "DOCKET_INFERENCE_HOST"):
        monkeypatch.delenv(name, raising=False)
    return path


def test_the_file_is_read_under_the_environment(tmp_path, monkeypatch):
    saved(tmp_path, monkeypatch, "# c\nDOCKET_GEN_MODEL=m1\nDOCKET_REASONING=HIGH\nDOCKET_DATA_DIR=/elsewhere\nOLLAMA_HOST=http://127.0.0.1:5\n")
    s = Settings()
    assert (s.gen_model, s.reasoning, str(s.data_dir) == "/elsewhere") == ("m1", "high", False)
    monkeypatch.setenv("DOCKET_GEN_MODEL", "")          # empty is not set
    assert Settings().gen_model == "m1"
    monkeypatch.setenv("DOCKET_GEN_MODEL", "m2")
    assert Settings().gen_model == "m2" and Settings(gen_model="m3").gen_model == "m3"
    config = provider.resolve(Settings())
    assert (config.host, config.is_default) == ("http://127.0.0.1:5", False)
    assert effective_env({"OLLAMA_HOST": "x"}) == {"OLLAMA_HOST": "x"}   # an environment naming no file reads none


def test_isolation_reads_only_a_named_file(tmp_path):
    assert provider_file({"DOCKET_ISOLATED": "1", "HOME": str(tmp_path)}) is None
    assert provider_file({"DOCKET_ISOLATED": "1", "DOCKET_CONFIG_FILE": "/f"}) == Path("/f")


def test_empty_environment_uses_defaults_and_unknown_reasoning_uses_auto(monkeypatch):
    from docket.core.config import DEFAULT_GEN_MODEL

    monkeypatch.delenv("DOCKET_CONFIG_FILE", raising=False)
    monkeypatch.setenv("DOCKET_ISOLATED", "1")
    monkeypatch.setenv("DOCKET_GEN_MODEL", "")
    monkeypatch.setenv("DOCKET_REASONING", "invalid")
    assert Settings().gen_model == DEFAULT_GEN_MODEL
    assert Settings().reasoning == "auto"


def test_remote_settings_keep_both_safety_gates(tmp_path, monkeypatch):
    saved(tmp_path, monkeypatch, "DOCKET_INFERENCE_HOST=http://models.example.test\n"
          "DOCKET_ALLOW_REMOTE_INFERENCE=true\nDOCKET_ALLOW_INSECURE_REMOTE_INFERENCE=true\n"
          "DOCKET_ALLOW_REMOTE_PLANNER=true\nDOCKET_REASONING=low\n")
    monkeypatch.delenv("DOCKET_ALLOW_REMOTE_INFERENCE", raising=False)
    monkeypatch.delenv("DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE", raising=False)
    assert provider.resolve(Settings()).remote
    assert effective_env()["DOCKET_ALLOW_REMOTE_PLANNER"] == "true"
    monkeypatch.setenv("DOCKET_ALLOW_REMOTE_INFERENCE", "false")
    with pytest.raises(gateway.InferenceConfigError, match="DOCKET_ALLOW_REMOTE_INFERENCE"):
        provider.resolve(Settings())
    monkeypatch.setenv("DOCKET_ALLOW_REMOTE_INFERENCE", "true")
    monkeypatch.setenv("DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE", "false")
    with pytest.raises(gateway.InferenceConfigError, match="not https"):
        provider.resolve(Settings())


def shown(family, *caps):
    return SimpleNamespace(capabilities=list(caps), details=SimpleNamespace(family=family))


def test_reasoning_follows_capabilities_not_names():
    def sent(show, level, model="m"):
        return capabilities.think_value(capabilities.reasoning_style(model, show), level)

    assert sent(shown("gptoss", "thinking"), "off") == ("low", 1200)
    assert sent(shown("gptoss", "thinking"), "high") == ("high", 3600)
    assert sent(shown("qwen3", "thinking"), "auto") == (False, 0)
    assert sent(shown("qwen3", "thinking"), "low") == (True, 3600)
    assert sent(shown("llama", "completion"), "high", "gpt-oss:x") == (False, 0)
    assert sent(None, "auto", "gpt-oss:20b") == ("low", 1200)
    assert sent(None, "medium", "qwen3:14b") == (True, 3600)


def test_the_gateway_sends_think_and_room(monkeypatch):
    calls = []
    backend = SimpleNamespace(show=lambda model: shown("gptoss", "thinking"),
                              generate=lambda **kw: calls.append(kw) or {"response": "", "done_reason": "length"})
    g = gateway.OllamaGateway(config=Settings(reasoning="medium", num_ctx=1000, num_predict=100))
    monkeypatch.setattr(g, "_backend", lambda: backend)
    g.generate(system="s", prompt="p", think=False)     # the least a level model does: not asked twice
    assert [(c["think"], c["options"]) for c in calls] == [("low", {"num_ctx": 2200, "num_predict": 1300})]
    calls.clear()
    g.generate(system="s", prompt="p", think=True)      # thought the budget away: once more with the minimum
    assert [(c["think"], c["options"]["num_predict"]) for c in calls] == [("medium", 2500), ("low", 1300)]


def test_stream_and_vision_use_the_server_capabilities_and_cache_show(monkeypatch):
    calls, descriptions = [], []

    def generate(**kw):
        calls.append(kw)
        return iter([{"response": "ok"}]) if kw.get("stream") else {"response": "ok"}

    backend = SimpleNamespace(show=lambda m: descriptions.append(m) or shown("qwen3", "thinking", "vision"),
                              generate=generate)
    g = gateway.OllamaGateway(gen_model="renamed-model", config=Settings(reasoning="low", num_ctx=1000, num_predict=100))
    monkeypatch.setattr(g, "_backend", lambda: backend)
    assert list(g.generate_stream(system="s", prompt="p")) == ["ok"]
    assert g.describe_image(b"image", prompt="p", model="renamed-model") == "ok"
    assert descriptions == ["renamed-model"]
    assert all(c["think"] is True and c["options"] == {"num_ctx": 4600, "num_predict": 3700} for c in calls)
    assert calls[1]["images"] == [b"image"]


def test_the_shell_loader_parses_and_never_executes(tmp_path):
    (tmp_path / "provider.env").write_text("DOCKET_GEN_MODEL=$(touch pwned)\nDOCKET_ALLOW_REMOTE_INFERENCE=true\nPATH=/x\n")
    script = (f'. "{ROOT}/scripts/launch/inference.sh"; docket_load_config; echo "$DOCKET_GEN_MODEL|${{DOCKET_ALLOW_REMOTE_INFERENCE:-}}"; '
              'docket_opted_in DOCKET_ALLOW_REMOTE_INFERENCE && echo in; DOCKET_ALLOW_REMOTE_INFERENCE=false; docket_opted_in DOCKET_ALLOW_REMOTE_INFERENCE || echo out')
    done = subprocess.run(["bash", "-c", script], cwd=tmp_path, capture_output=True, text=True, timeout=30,
                          env={"PATH": "/usr/bin:/bin", "DOCKET_CONFIG_FILE": str(tmp_path / "provider.env")})
    assert done.stdout.split("\n")[:3] == ["$(touch pwned)|", "in", "out"], done.stderr
    assert not (tmp_path / "pwned").exists()


def test_docket_provider_saves_reasoning(tmp_path):
    prefix = tmp_path / "prefix"
    for name in ("bin", "lib", "venv/bin"):
        (prefix / name).mkdir(parents=True)
    import shutil, sys
    shutil.copy(ROOT / "packaging/launcher/docket-provider", prefix / "bin/docket-provider")
    shutil.copy(ROOT / "packaging/launcher/docket-env.sh", prefix / "lib/docket-env.sh")
    (prefix / "venv/bin/python").symlink_to(sys.executable)
    env = {"PATH": "/usr/bin:/bin", "HOME": str(tmp_path), "DOCKET_DATA_DIR": str(tmp_path / "d"),
           "DOCKET_CONFIG_FILE": str(tmp_path / "c.env")}
    run = lambda *a: subprocess.run(["bash", str(prefix / "bin/docket-provider"), *a], env=env, capture_output=True, text=True, timeout=30)
    assert run("set-reasoning", "high").returncode == 0 and "DOCKET_REASONING=high" in (tmp_path / "c.env").read_text()
    assert run("set-reasoning", "max").returncode == 2
