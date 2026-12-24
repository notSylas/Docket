"""Recognizers on the control sentences, and what the confirmation rule does with them.

  compare_stt.py synth        synthetic speech (several TTS voices x clean / noisy / quiet); NOT a measure of human speech
  compare_stt.py recordings   your own recordings from demo/record-set.sh

Reports per recognizer: material items correct, word error rate, latency; and per primary+checker pair:
unnecessary confirmations (asked although the primary was right) and silent material errors (wrong and not asked)."""
import json, pathlib, subprocess, sys, tempfile, time, urllib.request, uuid, socket

import numpy as np, soundfile as sf
from scipy.signal import resample_poly

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from assess import assess, items, canonical
from stt_correct import correct

LINES = (ROOT / "bench/stt_controls.txt").read_text().splitlines()
VOCAB = ["Board-Memo-Q2-FY2025-26.docx", "Ops-Review-Q2-FY2025-26.pptx", "Compensation-Policy-Note.docx"]
MODELS = {"small.en": "ggml-small.en.bin", "turbo": "ggml-large-v3-turbo.bin", "parakeet": None}


def wer(ref, hyp):
    r, h = canonical(ref).split(), canonical(hyp).split()
    d = list(range(len(h) + 1))
    for i, a in enumerate(r, 1):
        prev, d[0] = d[0], i
        for j, b in enumerate(h, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (a != b))
    return d[-1], len(r)


def serve(cmd):
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        port = s.getsockname()[1]
    p = subprocess.Popen(cmd + ["--port", str(port)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    for _ in range(600):
        try:
            socket.create_connection(("127.0.0.1", port), 0.2).close()
            return p, port
        except OSError:
            time.sleep(0.1)
    raise SystemExit("server did not start")


def transcribe(port, wav):
    b = uuid.uuid4().hex
    body = b"".join(f'--{b}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode()
                    for k, v in (("response_format", "verbose_json"), ("language", "en"), ("temperature", "0.0"), ("no_language_probabilities", "true")))
    body += f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="u.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode() + wav + f"\r\n--{b}--\r\n".encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/inference", body, {"Content-Type": f"multipart/form-data; boundary={b}"})
    out = json.load(urllib.request.urlopen(req, timeout=120))
    words = []
    for seg in out.get("segments", []):
        for w in seg.get("words", []):
            if words and not w["word"].startswith(" ") and w["word"].isalnum():
                words[-1] = [words[-1][0] + w["word"], min(words[-1][1], w["probability"])]
            else:
                words.append([w["word"], w["probability"]])
    return " ".join(out["text"].split()), words


def synth_set():
    """Voices x conditions, generated once from the listening-set engines."""
    out = ROOT / "samples/stt_controls"
    if out.exists():
        return
    raise SystemExit("run: .venv-kitten/bin/python -I bench/make_stt_controls.py first")


def cases(kind):
    if kind == "recordings":
        for i, ref in enumerate(LINES, 1):
            p = ROOT / f"samples/recordings/{i:02d}.wav"
            if p.exists():
                yield f"{i:02d}", "human", ref, p.read_bytes()
        return
    room = sf.read(ROOT / "sessions/mic/ambient_d07.wav", dtype="float32")[0][8000:]
    room = resample_poly(room, 1, 3).astype(np.float32)
    rng = np.random.default_rng(7)
    synth_set()
    db = lambda x: 20 * np.log10(max(np.sqrt(np.mean(x[np.abs(x) > 0.01] ** 2)), 1e-6))
    for p in sorted((ROOT / "samples/stt_controls").glob("*/*.wav")):
        x, sr = sf.read(p, dtype="float32")
        x = resample_poly(x, 16000, sr).astype(np.float32)
        ref = LINES[int(p.stem) - 1]
        noise = rng.standard_normal(len(x)).astype(np.float32)
        for cond, y in (("clean", x),
                        ("noisy", x + noise * 10 ** ((db(x) - 10) / 20)),                       # 10 dB SNR white noise
                        ("quiet", x * 10 ** ((-45 - db(x)) / 20) + np.resize(room, len(x)))):   # -45 dBFS over your room
            buf = tempfile.SpooledTemporaryFile()
            sf.write(buf, np.clip(y, -1, 1), 16000, format="WAV", subtype="PCM_16")
            buf.seek(0)
            yield f"{p.parent.name}/{p.stem}", cond, ref, buf.read()


def main(kind):
    data = list(cases(kind))
    if not data:
        raise SystemExit("no recordings yet: run demo/record-set.sh")
    hyps, secs = {}, {}
    for name, model in MODELS.items():
        cmd = ([str(ROOT / ".venv/bin/python"), "-I", str(ROOT / "tools/parakeet_server.py")] if model is None else
               [str(ROOT / "build/whisper.cpp/build/bin/whisper-server"), "-m", str(ROOT / "models/whisper" / model), "-t", "8", "--host", "127.0.0.1"])
        server, port = serve(cmd)
        try:
            time.sleep(1)
            transcribe(port, data[0][3])
            hyps[name], secs[name] = [], []
            for _, _, _, wav in data:
                t0 = time.perf_counter()
                hyps[name].append(transcribe(port, wav))
                secs[name].append(time.perf_counter() - t0)
        finally:
            server.kill()
    conds = sorted({c for _, c, _, _ in data})
    report = {"set": kind, "utterances": len(data), "recognizers": {}, "policies": {}, "errors": []}
    right = {m: [items(d[2], VOCAB) == items(correct(h[0])["text"], VOCAB) for d, h in zip(data, hyps[m])] for m in MODELS}
    for m in MODELS:
        errs = [wer(d[2], h[0]) for d, h in zip(data, hyps[m])]
        report["recognizers"][m] = {
            "material_items_correct": f"{sum(right[m])}/{len(data)}",
            **{f"material_correct_{c}": f"{sum(r for r, d in zip(right[m], data) if d[1] == c)}/{sum(d[1] == c for d in data)}" for c in conds},
            "wer": round(sum(e for e, _ in errs) / sum(n for _, n in errs), 4),
            "latency_ms_median": round(1000 * float(np.median(secs[m]))), "latency_ms_p95": round(1000 * float(np.percentile(secs[m], 95)))}
    for primary in MODELS:
        for checker in MODELS:
            if primary == checker:
                continue
            asked = [bool(assess(correct(h[0])["text"], correct(o[0])["text"], h[1], VOCAB)["risks"])
                     for h, o in zip(hyps[primary], hyps[checker])]
            report["policies"][f"{primary} checked by {checker}"] = {
                "asked": sum(asked), "unnecessary": sum(a and r for a, r in zip(asked, right[primary])),
                "unnecessary_pct_of_correct": round(100 * sum(a and r for a, r in zip(asked, right[primary])) / max(sum(right[primary]), 1), 1),
                "silent_material_errors": sum(not a and not r for a, r in zip(asked, right[primary])),
                "errors_caught": sum(a and not r for a, r in zip(asked, right[primary]))}
    for i, d in enumerate(data):
        for m in MODELS:
            if not right[m][i]:
                report["errors"].append({"id": d[0], "condition": d[1], "model": m, "said": d[2], "heard": hyps[m][i][0]})
    (ROOT / f"results/stt_compare_{kind}.json").write_text(json.dumps(report, indent=1))
    print(json.dumps({k: v for k, v in report.items() if k != "errors"}, indent=1))


if __name__ == "__main__":
    main(sys.argv[1])
