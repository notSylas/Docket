"""Read-only compatibility probe: what this machine could host next to the language model, from numbers read here (Ollama's loaded size,
free RAM, GPU memory if a tool reports it) and the published figures in COMPAT_SHORTLIST (see SPEECH_MODEL_INVESTIGATION.md).
It loads nothing, downloads nothing and opens no audio device."""
import json, os, shutil, subprocess, urllib.request

# (name, GB at the stated precision, runs on CPU, ROCm status, license of weights) from official model cards / READMEs; see the .md for sources.
CANDIDATES = [
    ("Moshi 7B int8 (Candle)",           8.0, "yes, slow",     "unverified (Candle: CUDA/Metal/CPU)", "CC-BY-4.0"),
    ("Moshi 7B bf16",                   16.0, "no",            "unverified",                          "CC-BY-4.0"),
    ("Moshi 7B q4 (MLX only)",           4.0, "n/a (Apple)",   "n/a",                                 "CC-BY-4.0"),
    ("PersonaPlex 7B bf16",             16.7, "--cpu-offload", "unverified (NVIDIA-tested: A100/H100)", "NVIDIA Open Model License (code MIT)"),
    ("Kyutai STT 1B en/fr",              2.0, "unverified",    "unverified (README lists CUDA/MLX)",   "CC-BY-4.0"),
    ("Parakeet realtime EOU 120M",       0.5, "yes (ONNX)",    "n/a on CPU",                           "NVIDIA Open Model License (verify)"),
    ("Parakeet TDT 0.6B v2 int8 (in use)", 0.7, "yes",         "n/a on CPU",                           "CC-BY-4.0"),
]


def gb(n): return round(n / 1e9, 1)


def ollama():
    try:
        d = json.load(urllib.request.urlopen("http://127.0.0.1:11434/api/ps", timeout=3))
        return [(m["name"], gb(m.get("size_vram", 0)), gb(m.get("size", 0))) for m in d.get("models", [])]
    except Exception as e:
        return f"unavailable ({type(e).__name__})"


if __name__ == "__main__":
    mem = {l.split(":")[0]: int(l.split()[1]) // 1024 for l in open("/proc/meminfo") if l.split(":")[0] in ("MemTotal", "MemAvailable")}
    loaded = ollama()
    used = sum(v for _, v, _ in loaded) if isinstance(loaded, list) else None
    total_vram = 16.0       # RX 9070 XT (given); no vendor tool is required for this probe
    print(f"RAM: {mem['MemTotal']/1024:.0f} GB total, {mem['MemAvailable']/1024:.0f} GB available")
    print(f"Ollama resident models (GB in VRAM): {loaded}")
    free = None if used is None else round(total_vram - used, 1)
    print(f"GPU memory left beside them, assuming {total_vram:.0f} GB card: {free} GB   (rocm-smi: {'present' if shutil.which('rocm-smi') else 'not installed'})\n")
    for name, need, cpu, rocm, lic in CANDIDATES:
        if free is None: fit = "unknown"
        elif need <= free: fit = "fits beside the language model"
        elif need <= total_vram: fit = "only if the language model is unloaded first (sequential residency; each switch costs a model load)"
        else: fit = "does not fit on the card; CPU offload only"
        print(f"- {name}: ~{need} GB | {fit} | CPU: {cpu} | ROCm: {rocm} | weights: {lic}")
