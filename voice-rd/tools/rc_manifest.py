"""Pins the release candidate: model hashes, source commit, binaries, Python packages, acceleration backend.
`manifest` writes RC_MANIFEST.json; `verify` recomputes and lists every difference (exit 1 if any)."""
import hashlib, json, pathlib, subprocess, sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
OUT = ROOT / "RC_MANIFEST.json"
MODELS = ["models/whisper/ggml-large-v3-turbo.bin", "models/whisper/ggml-large-v3-turbo-q5_0.bin", "models/whisper/ggml-small.en.bin",
          "models/silero_vad.onnx", "models/smart-turn/smart-turn-v3.2-cpu.onnx"]
MODEL_DIRS = ["models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8",
              "models/streaming/sherpa-onnx-nemotron-speech-streaming-en-0.6b-560ms-int8-2026-04-25", "models/supertonic3"]
VENVS = [".venv", ".venv-kivon", ".venv-pocket", ".venv-kitten", ".venv-supertonic"]


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for block in iter(lambda: f.read(1 << 20), b""):
            h.update(block)
    return h.hexdigest()


def out(*cmd):
    try:
        return subprocess.run(cmd, capture_output=True, text=True, timeout=60).stdout.strip()
    except (OSError, subprocess.TimeoutExpired):
        return ""


def packages(venv):
    names = []
    for d in (ROOT / venv).glob("lib/python*/site-packages/*.dist-info"):
        names.append(d.name[: -len(".dist-info")])
    return sorted(names)


def build():
    files = [m for m in MODELS] + sorted(str(p.relative_to(ROOT)) for d in MODEL_DIRS for p in (ROOT / d).rglob("*") if p.is_file())
    ollama = {line.split()[0]: line.split()[1] for line in out("ollama", "list").splitlines()[1:]}
    return {
        "speech_recognition": {"primary": "whisper large-v3-turbo q5_0, GPU (ROCm/HIP)", "fallback": "whisper small.en, CPU",
                               "second_opinion_and_wake": "parakeet-tdt-0.6b-v2 int8, CPU", "previews": "nemotron-speech-streaming-en-0.6b int8, CPU"},
        "speech_synthesis": {"default": "Supertonic 3, voice F1 (release candidate launcher)", "fallback": "Pocket TTS (english_2026-10), voice george",
                             "alternatives": ["Supertonic M1", "Kokoro af_heart", "Kitten mini Eleanor and Danny"]},
        "whisper_cpp_commit": out("git", "-C", str(ROOT / "build/whisper.cpp"), "rev-parse", "HEAD"),
        "language_model": {n: ollama.get(n, "missing") for n in ("qwen3:14b", "qwen3-embedding:0.6b")},
        "rocm": out("sh", "-c", "cat /opt/rocm/.info/version 2>/dev/null"),
        "models_sha256": {f: (sha(ROOT / f) if (ROOT / f).is_file() else "missing") for f in files},
        "binaries_present": {b: (ROOT / b).exists() for b in ("build/whisper.cpp/build-hip/bin/whisper-server",
                             "build/whisper.cpp/build/bin/whisper-server", "bin/pocket-rust", "runtime/target/release/docket-voice-rd")},
        "python_packages": {v: packages(v) for v in VENVS},
    }


def differences(a, b, at=""):
    if isinstance(a, dict) and isinstance(b, dict):
        return [d for k in sorted(set(a) | set(b)) for d in differences(a.get(k), b.get(k), f"{at}/{k}")]
    return [] if a == b else [f"{at}: manifest {str(a)[:70]!r}, this machine {str(b)[:70]!r}"]


if __name__ == "__main__":
    now = build()
    if sys.argv[1:] == ["manifest"]:
        OUT.write_text(json.dumps(now, indent=1) + "\n")
        print(f"wrote {OUT}")
    else:
        bad = differences(json.loads(OUT.read_text()), now)
        print("\n".join(bad) if bad else "release candidate matches the manifest")
        sys.exit(1 if bad else 0)
