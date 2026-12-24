"""First-launch environment diagnostics that `docket doctor` adds to the library checks.

Read-only. Nothing is started, loaded, downloaded or recorded: the audio check lists device names only, the library checks
only look for files and shared libraries. Each finding says what is missing, whether it matters, and what to do.
OK = ready, WARN = an optional part is missing or a feature will be limited, BLOCK = the product cannot work.
"""
from __future__ import annotations

import importlib.util
import os
from pathlib import Path
import shutil
import subprocess
import sys

from docket.inference.models import manager
from docket.operations.doctor import Check

_REQUIRED_MODULES = ("sqlalchemy", "alembic", "lancedb", "pyarrow", "pydantic", "typer")
_DOCUMENT_MODULES = ("docling", "rapidocr")


def _module_missing(names) -> list[str]:
    return [n for n in names if importlib.util.find_spec(n) is None]


def python_check() -> list[Check]:
    version = sys.version_info
    in_venv = sys.prefix != getattr(sys, "base_prefix", sys.prefix)
    out = []
    if (version.major, version.minor) != (3, 12):
        out.append(Check("Python", "WARN", f"Running Python {version.major}.{version.minor}; Docket is built and tested on 3.12.",
                         "Use the environment the installer created (python3.12 with venv)."))
    missing = _module_missing(_REQUIRED_MODULES)
    if missing:
        out.append(Check("Python environment", "BLOCK", "Required packages are missing: " + ", ".join(missing) + ".",
                         "Reinstall Docket (install.sh builds the environment from the bundled wheels)."))
    else:
        out.append(Check("Python environment", "OK", f"Python {version.major}.{version.minor}.{version.micro}"
                         + (" in a private virtual environment." if in_venv else " (not a virtual environment).")
                         + " Required packages import."))
    return out


_LAYOUT_REPO, _TABLE_REPO = "docling-project--docling-layout-heron", "docling-project--docling-models"
# The weights inside each: a folder whose weight file is absent (a partial download, or a copied cache whose links point
# nowhere) does not count.
_WEIGHTS = {_LAYOUT_REPO: "model.safetensors", _TABLE_REPO: "model_artifacts/tableformer/accurate/tableformer_accurate.safetensors"}
# The RapidOCR checkpoints Docling asks for by default: the ONNX set when onnxruntime imports, else the Torch set.
_OCR_ONNX = ("PP-OCRv6_det_small.onnx", "PP-OCRv6_rec_small.onnx", "ch_ppocr_mobile_v2.0_cls_mobile.onnx")
_OCR_TORCH = ("PP-OCRv6_det_small.pth", "PP-OCRv6_rec_small.pth", "ch_ptocr_mobile_v2.0_cls_mobile.pth", "ppocrv6_dict.txt")


def _ocr_models_dir() -> Path | None:
    """Where RapidOCR looks by default: its own package folder. Found without importing it."""
    spec = importlib.util.find_spec("rapidocr")
    where = list(spec.submodule_search_locations or []) if spec else []
    return Path(where[0]) / "models" if where else None


def document_models_check(env) -> Check:
    """Document analysis (PDF layout, tables, OCR) needs models that are not part of the program files."""
    missing = _module_missing(_DOCUMENT_MODULES)
    if missing:
        return Check("Document analysis", "WARN", "PDF and image analysis packages are missing: " + ", ".join(missing) + ".",
                     "Reinstall Docket; text, Office and spreadsheet files are not affected.")
    fix = "Models are not shipped. Run: docket models install --profile documents (README-INSTALL.md, section Document-analysis models)."
    artifacts = env.get("DOCLING_ARTIFACTS_PATH")
    if artifacts:  # docling then reads every model from this one folder
        where = f"{artifacts} (DOCLING_ARTIFACTS_PATH)"
        present = [(Path(artifacts) / repo / weights).is_file() for repo, weights in _WEIGHTS.items()]
        ocr_dir = Path(artifacts) / "RapidOcr"
    else:
        hf = Path(env.get("HF_HOME") or Path.home() / ".cache" / "huggingface")
        where = f"{hf} (HF_HOME)"
        present = [any(p.is_file() for p in (hf / "hub" / f"models--{repo}" / "snapshots").glob(f"*/{weights}"))
                   for repo, weights in _WEIGHTS.items()]
        ocr_dir = _ocr_models_dir()
    absent = [name for name, there in zip(("layout", "table structure"), present) if not there]
    if absent:
        return Check("Document analysis", "WARN",
                     f"The PDF {' and '.join(absent)} models are not in {where}; a PDF will fail to import.", fix)
    needed = _OCR_TORCH if _module_missing(("onnxruntime",)) else _OCR_ONNX
    lost = [name for name in needed if ocr_dir is None or not (ocr_dir / name).is_file()]
    if lost:
        return Check("Document analysis", "WARN",
                     f"Text recognition (OCR) models are not in {ocr_dir}: {', '.join(lost)}. PDFs with their own text are "
                     "read; scanned or mixed PDFs will fail to import.", fix)
    return Check("Document analysis", "OK", "PDF layout, table structure and OCR models are present.")


def libreoffice_check(settings, env) -> Check:
    configured = getattr(settings, "soffice_path", None)
    found = configured if configured and Path(configured).is_file() else shutil.which("soffice", path=env.get("PATH")) or shutil.which("libreoffice", path=env.get("PATH"))
    if found:
        return Check("LibreOffice (optional)", "OK", f"Found: {found}. Legacy Office files (.doc, .xls, .ppt, .rtf) can be read.")
    return Check("LibreOffice (optional)", "WARN", "Not found. Legacy Office files (.doc, .xls, .ppt, .rtf) cannot be read; everything else works.",
                 "Optional: sudo apt install libreoffice-core, or set DOCKET_SOFFICE_PATH.")


def _pactl(kind: str, env) -> list[str] | None:
    exe = shutil.which("pactl", path=env.get("PATH"))
    if not exe:
        return None
    try:
        done = subprocess.run([exe, "list", "short", kind], capture_output=True, text=True, timeout=3, check=False, env={**env, "LC_ALL": "C"})
    except (OSError, subprocess.SubprocessError):
        return None
    if done.returncode != 0:
        return None
    names = [line.split("\t")[1] for line in done.stdout.splitlines() if "\t" in line]
    return [n for n in names if not n.endswith(".monitor")]


def audio_check(env) -> Check:
    """Voice only. Lists names; opens no device and records nothing."""
    sources, sinks = _pactl("sources", env), _pactl("sinks", env)
    if sources is None or sinks is None:
        cards = Path("/proc/asound/cards")
        if cards.is_file() and cards.read_text(errors="replace").strip() not in ("", "--- no soundcards ---"):
            return Check("Audio devices (voice only)", "OK", "Sound cards are present (no PulseAudio/PipeWire tools were available to list them).")
        return Check("Audio devices (voice only)", "WARN", "No audio devices could be listed. The text assistant is not affected; voice needs a microphone and a speaker.",
                     "Connect an audio device and install PipeWire or PulseAudio (pactl) to select it.")
    if not sources or not sinks:
        lack = "microphone" if not sources else "speaker"
        return Check("Audio devices (voice only)", "WARN", f"No {lack} was found. Voice needs both; the text assistant is not affected.", f"Connect a {lack}, then run: docket doctor")
    return Check("Audio devices (voice only)", "OK", f"{len(sources)} microphone(s), {len(sinks)} speaker(s) found.")


def voice_runtime_check(env) -> Check:
    exe = env.get("DOCKET_VOICE_BIN") or shutil.which("docket-voice-rd", path=env.get("PATH"))
    if not exe or not Path(exe).is_file():
        return Check("Voice runtime (optional)", "WARN", "The voice program (docket-voice-rd) was not found; voice is not installed.",
                     "Optional. The text assistant is not affected.")
    root = Path(env.get("VOICE_RD_ROOT") or Path(exe).resolve().parent.parent / "voice")
    missing = [name for name in ("models/silero_vad.onnx",) if not (root / name).exists()]
    stt = any((root / "models" / d).exists() for d in ("sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8", "whisper"))
    if missing or not stt:
        need = missing + ([] if stt else ["a speech recognizer under models/ (whisper or parakeet)"])
        return Check("Voice runtime (optional)", "WARN", f"The voice program is installed but its speech models are not in {root}: " + ", ".join(need) + ".",
                     "Speech models are not shipped. Run: docket models install --profile voice --from DIR (README-INSTALL.md, section Voice).")
    return Check("Voice runtime (optional)", "OK", f"Voice program and speech model files found under {root}.")


def readiness_checks(env) -> list[Check]:
    """One line per optional feature, from the model inventory (`docket models list`): ready now, or what to run."""
    data = manager.report(dict(env), server=False)
    names = {"pdf_text": "PDF import (text pages)", "pdf_scanned": "PDF import (scanned pages)", "voice": "Voice (optional)"}
    out = []
    for feature in data["features"]:
        if feature["id"] not in names:
            continue
        if feature["ready"]:
            out.append(Check(names[feature["id"]], "OK", "Ready."))
        else:
            out.append(Check(names[feature["id"]], "WARN", "Not ready; missing: " + ", ".join(feature["missing"]) + ".",
                             f"Run: {feature['action']} (add --from DIR for an offline copy)."))
    return out


def desktop_libraries_check() -> Check | None:
    """The window needs GTK and WebKitGTK from the system. Only meaningful where a display is advertised."""
    ldconfig = shutil.which("ldconfig") or "/sbin/ldconfig"
    try:
        listing = subprocess.run([ldconfig, "-p"], capture_output=True, text=True, timeout=5, check=False).stdout
    except (OSError, subprocess.SubprocessError):
        return None
    if not listing:
        return None
    need = {"libwebkit2gtk-4.1.so.0": "libwebkit2gtk-4.1-0", "libgtk-3.so.0": "libgtk-3-0t64"}
    missing = [pkg for lib, pkg in need.items() if lib not in listing]
    if missing:
        return Check("Desktop window libraries", "WARN", "The desktop window needs system libraries that were not found: " + ", ".join(missing) + ".",
                     "Install: sudo apt install " + " ".join(missing) + ". The command line (docket) works without them.")
    return Check("Desktop window libraries", "OK", "GTK 3 and WebKitGTK 4.1 are installed.")


def environment_checks(settings, env=None) -> list[Check]:
    env = os.environ if env is None else env
    out = python_check()
    out.append(document_models_check(env))
    out.append(libreoffice_check(settings, env))
    desktop = desktop_libraries_check()
    if desktop:
        out.append(desktop)
    out.append(audio_check(env))
    out.append(voice_runtime_check(env))
    out.extend(readiness_checks(env))
    return out
