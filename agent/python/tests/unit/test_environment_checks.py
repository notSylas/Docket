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


def test_document_models_each_missing_set_is_reported(tmp_path, monkeypatch):
    ocr = tmp_path / "rapidocr-models"
    ocr.mkdir()
    monkeypatch.setattr(ec, "_module_missing", lambda names: ["onnxruntime"] if "onnxruntime" in names else [])
    monkeypatch.setattr(ec, "_ocr_models_dir", lambda: ocr)
    env = {"HF_HOME": str(tmp_path)}

    def check():
        return ec.document_models_check(env)

    assert check().status == "WARN" and "layout and table structure" in check().detail and "HF_HOME" in check().detail
    def install(repo):
        weights = tmp_path / "hub" / f"models--{repo}" / "snapshots" / "abc" / ec._WEIGHTS[repo]
        weights.parent.mkdir(parents=True)
        return weights

    # a copied cache whose link points nowhere is not an installed model
    weights = install(ec._LAYOUT_REPO)
    weights.symlink_to(tmp_path / "absent")
    assert "layout and table structure" in check().detail
    weights.unlink()
    weights.write_text("x")
    assert check().status == "WARN" and "table structure" in check().detail and "layout" not in check().detail
    install(ec._TABLE_REPO).write_text("x")
    # layout and table models present, OCR checkpoints absent: not OK
    assert check().status == "WARN" and "OCR" in check().detail and "PP-OCRv6_det_small.pth" in check().detail
    for name in ec._OCR_TORCH[:-1]:
        (ocr / name).write_text("x")
    assert check().status == "WARN" and ec._OCR_TORCH[-1] in check().detail
    (ocr / ec._OCR_TORCH[-1]).write_text("x")
    assert check().status == "OK"


def test_document_models_follow_docling_artifacts_path_and_onnx(tmp_path, monkeypatch):
    monkeypatch.setattr(ec, "_module_missing", lambda names: [])  # onnxruntime present: the ONNX checkpoints
    env = {"DOCLING_ARTIFACTS_PATH": str(tmp_path)}
    for repo, weights in ec._WEIGHTS.items():
        (tmp_path / repo / weights).parent.mkdir(parents=True)
        (tmp_path / repo / weights).write_text("x")
    assert ec.document_models_check(env).status == "WARN"
    (tmp_path / "RapidOcr").mkdir()
    for name in ec._OCR_ONNX:
        (tmp_path / "RapidOcr" / name).write_text("x")
    assert ec.document_models_check(env).status == "OK"


def test_environment_checks_run_read_only_and_never_block_on_optional_parts(tmp_path):
    results = ec.environment_checks(SimpleNamespace(soffice_path=None), {"PATH": str(tmp_path), "HF_HOME": str(tmp_path)})
    assert results and by_name(results, "Python environment").status in ("OK", "BLOCK")
    assert all(c.fix for c in results if c.status != "OK")
    assert not any(c.status == "BLOCK" for c in results if "optional" in c.name.lower() or "voice" in c.name.lower())


def test_doctor_names_each_feature_that_is_not_ready_and_the_command(tmp_path):
    env = {"PATH": str(tmp_path), "DOCKET_PREFIX": str(tmp_path / "p"), "DOCKET_OCR_MODEL_DIR": str(tmp_path / "ocr")}
    checks = ec.readiness_checks(env)
    assert [c.status for c in checks] == ["WARN", "WARN", "WARN"]
    assert "docket models install --profile documents" in checks[0].fix
    assert "rapidocr" in checks[1].detail and "voice-program" in checks[2].detail
