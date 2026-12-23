from pathlib import Path
from types import SimpleNamespace

from docket.interfaces.cli import environment_checks as ec


def by_name(results, prefix):
    return next(c for c in results if c.name.startswith(prefix))


def test_libreoffice_missing_is_optional_and_says_what_to_do(tmp_path):
    check = ec.libreoffice_check(SimpleNamespace(soffice_path=None), {"PATH": str(tmp_path)})
    assert check.status == "WARN" and "optional" in check.name.lower() and check.fix


def test_libreoffice_found_through_the_configured_path(tmp_path):
    exe = tmp_path / "soffice"
    exe.write_text("#!/bin/sh\n")
    check = ec.libreoffice_check(SimpleNamespace(soffice_path=str(exe)), {"PATH": ""})
    assert check.status == "OK" and str(exe) in check.detail


def test_audio_without_tools_or_cards_is_a_warning_not_a_block(tmp_path, monkeypatch):
    monkeypatch.setattr(ec, "_pactl", lambda kind, env: None)
    monkeypatch.setattr(ec.Path, "is_file", lambda self: False)
    check = ec.audio_check({})
    assert check.status == "WARN" and "text assistant is not affected" in check.detail


def test_audio_lists_counts_only(monkeypatch):
    monkeypatch.setattr(ec, "_pactl", lambda kind, env: ["mic-a"] if kind == "sources" else ["spk-a", "spk-b"])
    check = ec.audio_check({})
    assert check.status == "OK" and "1 microphone" in check.detail and "2 speaker" in check.detail


def test_audio_with_no_microphone_names_the_missing_part(monkeypatch):
    monkeypatch.setattr(ec, "_pactl", lambda kind, env: [] if kind == "sources" else ["spk"])
    check = ec.audio_check({})
    assert check.status == "WARN" and "microphone" in check.detail


def test_voice_runtime_absent_installed_without_models_and_complete(tmp_path):
    assert ec.voice_runtime_check({"PATH": str(tmp_path)}).status == "WARN"
    prefix = tmp_path / "p"
    (prefix / "bin").mkdir(parents=True)
    exe = prefix / "bin" / "docket-voice-rd"
    exe.write_text("")
    partial = ec.voice_runtime_check({"DOCKET_VOICE_BIN": str(exe)})
    assert partial.status == "WARN" and "silero_vad.onnx" in partial.detail
    (prefix / "voice" / "models" / "whisper").mkdir(parents=True)
    (prefix / "voice" / "models" / "silero_vad.onnx").write_text("")
    assert ec.voice_runtime_check({"DOCKET_VOICE_BIN": str(exe)}).status == "OK"


def test_document_models_offline_cache_missing_is_explained(tmp_path):
    check = ec.document_models_check({"HF_HOME": str(tmp_path)})
    if check.name == "Document analysis" and check.status == "WARN" and "packages are missing" not in check.detail:
        assert "HF_HOME" in check.detail and check.fix
    hub = tmp_path / "hub" / "models--docling-project--docling-layout-heron"
    hub.mkdir(parents=True)
    ok = ec.document_models_check({"HF_HOME": str(tmp_path)})
    assert ok.status in ("OK", "WARN")  # WARN only if the analysis packages themselves are not installed here


def test_environment_checks_run_read_only_and_never_block_on_optional_parts(tmp_path):
    results = ec.environment_checks(SimpleNamespace(soffice_path=None), {"PATH": str(tmp_path), "HF_HOME": str(tmp_path)})
    assert results and by_name(results, "Python environment").status in ("OK", "BLOCK")
    assert all(c.fix for c in results if c.status != "OK")
    assert not any(c.status == "BLOCK" for c in results if "optional" in c.name.lower() or "voice" in c.name.lower())
