"""Does a live voice server sound like the build the founder rated? Objective proxies only (pitch, pace, spectrum), not a
listening test. Generates the rated texts through: the rated API path, the Python server, the old Rust server."""
import io, json, os, pathlib, socket, subprocess, sys, time, urllib.parse, urllib.request
import numpy as np, soundfile as sf
os.environ["HF_HUB_OFFLINE"] = "1"

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from norm_worker import handle
from importlib.util import spec_from_file_location, module_from_spec
spec = spec_from_file_location("voice_set", ROOT / "bench/voice_set.py"); vs = module_from_spec(spec); spec.loader.exec_module(vs)
ENV = dict(os.environ, HF_HOME=str(ROOT / "models/hf"), HF_HUB_OFFLINE="1"); ENV.pop("HF_TOKEN", None)
OUT = ROOT / "samples/voice_match"
VOICE, TAKES = "george", 3


def server(kind):
    s = socket.socket(); s.bind(("127.0.0.1", 0)); port = s.getsockname()[1]; s.close()
    if kind == "python-server":
        cmd = [ROOT / ".venv-pocket/bin/python", "-I", "-m", "pocket_tts", "serve", "--language", "english_2026-10", "--default-voice", VOICE]
    else:
        py = next((ROOT / ".venv-pocket/lib").glob("python*"))
        snap = next((ROOT / "models/hf/hub/models--kyutai--pocket-tts-without-voice-cloning/snapshots").glob("a7056f5*"))
        cmd = [next((ROOT / "bin/pocket-rust").glob("pocket-tts-*")) / "pocket-tts", "serve", "--config",
               py / "site-packages/pocket_tts/config/english_2026-10.yaml", "--default-voice",
               snap / f"languages/english_2026-10/embeddings/{VOICE}.safetensors"]
    p = subprocess.Popen([*map(str, cmd), "--host", "127.0.0.1", "--port", str(port)], env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(600):
        try: socket.create_connection(("127.0.0.1", port), 0.2).close(); break
        except OSError: time.sleep(0.1)
    def synth(text):
        b = urllib.request.urlopen(f"http://127.0.0.1:{port}/tts", urllib.parse.urlencode({"text": text}).encode(), timeout=120).read()
        i = b.index(b"data") + 8
        return np.frombuffer(b[i:len(b) - (len(b) - i) % 2], "<i2").astype(np.float32) / 32768
    return p, synth


def measure(x, sr=24000):
    n, hop = 1024, 256
    frames = np.stack([x[i:i + n] for i in range(0, len(x) - n, hop)])
    rms = np.sqrt((frames ** 2).mean(1)); voiced = frames[rms > 0.1 * rms.max()]
    f0 = []
    for f in voiced:
        f = f - f.mean(); ac = np.fft.irfft(np.abs(np.fft.rfft(f, 2 * n)) ** 2)[:n]
        lo, hi = sr // 400, sr // 60
        k = lo + int(np.argmax(ac[lo:hi]))
        if ac[k] > 0.45 * ac[0]: f0.append(sr / k)
    ltas = 10 * np.log10((np.abs(np.fft.rfft(voiced * np.hanning(n))) ** 2).mean(0) + 1e-12)
    # 32 log-spaced bands, level removed: timbre, not loudness
    edges = np.unique(np.geomspace(2, len(ltas), 33).astype(int))
    bands = np.array([ltas[a:b].mean() for a, b in zip(edges, edges[1:])])
    return {"f0": float(np.median(f0)), "speech_s": len(voiced) * hop / sr, "bands": bands - bands.mean()}


if __name__ == "__main__":
    texts = {k: handle({"op": "tts", "text": t})["spoken"] for k, t in vs.TEXTS.items()}
    got = {}
    api, rate = vs.engine("pocket", VOICE); assert rate == 24000
    servers = {k: server(k) for k in ("python-server", "rust-3.3.0")}
    try:
        for name, synth in [("rated-api", api), *((k, v[1]) for k, v in servers.items())]:
            d = OUT / name; d.mkdir(parents=True, exist_ok=True)
            got[name] = []
            for take in range(TAKES):
                for key, text in texts.items():
                    x = synth(text)
                    if take == 0: sf.write(d / f"{key}.wav", x, 24000, subtype="PCM_16")
                    got[name].append((key, measure(x)))
    finally:
        for p, _ in servers.values(): p.terminate()
    ref = {k: {m: np.mean([r[m] for key, r in got["rated-api"] if key == k], axis=0) for m in ("f0", "speech_s", "bands")} for k in texts}
    report = {}
    for name, rows in got.items():
        report[name] = {"median_f0_hz": round(float(np.median([r["f0"] for _, r in rows])), 1),
                        "pace_vs_rated": round(float(np.mean([r["speech_s"] / ref[k]["speech_s"] for k, r in rows])), 3),
                        "spectrum_distance_db": round(float(np.mean([np.sqrt(((r["bands"] - ref[k]["bands"]) ** 2).mean()) for k, r in rows])), 2)}
    (ROOT / "results/voice_match.json").write_text(json.dumps(report, indent=1))
    print(json.dumps(report, indent=1))
