"""Supplemental round-trip check: transcribe each TTS sample with a fixed recognizer (whisper small.en) and compare to the source text.
Counts omitted words (deletions), inserted/repeated words (insertions), substitutions, and critical-number recall. NOT a speech-quality grade."""
import json, pathlib, sys, subprocess, numpy as np, soundfile as sf, scipy.signal as ss, collections, jiwer
ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "bench"))
from stt_score import canon
ann = {"cur1": ["1234567.5", "188000"], "cur2": ["2.5", "3"], "cur3": ["1234567", "987654", "2025", "2026"], "date1": ["3", "2026", "15"], "date2": ["2025", "2027", "31"],
       "pct1": ["18.4", "12.5", "5.9"], "cite1": ["4.2", "17", "12", "2025"], "neg1": ["45000"], "unc2": ["15"], "tech2": ["250"],
       "long1": ["4850000000", "4120000000", "22.5", "31.8", "7.3", "41", "2025"], "long2": ["1200", "85", "1150", "14", "2026", "50"]}
scripts = {s["id"]: s for s in json.load(open(ROOT / "bench/tts_scripts.json"))}
skip = ("jane", "am_michael")
tmp = ROOT / "samples/_rt16"; tmp.mkdir(exist_ok=True); res = collections.defaultdict(lambda: dict(h=0, s=0, d=0, i=0, n=0, nok=0, utt=0, bad=[]))
for d in sorted((ROOT / "samples/raw").iterdir()):
    if any(k in d.name for k in skip): continue
    for sid, s in scripts.items():
        w = d / f"{sid}.wav"
        if not w.exists(): continue
        x, sr = sf.read(w, dtype="float32"); x = x if x.ndim == 1 else x.mean(1)
        sf.write(tmp / "a.wav", ss.resample_poly(x, 16000, sr).astype(np.float32), 16000)
        out = subprocess.run([str(ROOT / "bin/whisper-cli"), "-m", str(ROOT / "models/whisper/ggml-small.en.bin"), "-f", str(tmp / "a.wav"), "-t", "8", "-nt", "-np", "-l", "en"], capture_output=True, text=True).stdout
        hyp = canon(" ".join(out.split())); ref = canon(s["text"]); o = jiwer.process_words(ref, hyp)
        r = res[d.name]; r["h"] += o.hits; r["s"] += o.substitutions; r["d"] += o.deletions; r["i"] += o.insertions; r["utt"] += 1
        hs = set(hyp.split())
        for n in ann.get(sid, []):
            r["n"] += 1; ok = n in hs; r["nok"] += ok
            if not ok: r["bad"].append(f"{sid}:{n}")
print("| engine/voice | utt | WER | omitted words | inserted/repeated words | substitutions | number recall | numbers missed |\n|---|---|---|---|---|---|---|---|")
for k, r in res.items():
    N = r["h"] + r["s"] + r["d"]
    print(f'| {k} | {r["utt"]} | {(r["s"]+r["d"]+r["i"])/N:.3f} | {r["d"]} | {r["i"]} | {r["s"]} | {r["nok"]}/{r["n"]} | {", ".join(r["bad"][:8])} |')
