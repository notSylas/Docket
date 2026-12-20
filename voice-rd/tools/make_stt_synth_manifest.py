"""Synthetic-speech STT manifest (SUPPLEMENTARY ONLY; clean TTS audio flatters every recognizer). Uses the TTS benchmark WAVs
already generated, resampled to 16 kHz. Annotations list critical numbers and expected negation count."""
import json, pathlib, sys, numpy as np, soundfile as sf, scipy.signal as ss
ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "tools"))
ann = {"cur1": ["1234567.5", "188000"], "cur2": ["2.5", "3"], "cur3": ["1234567", "987654", "2025", "26"], "date1": ["3", "2026", "15"],
       "date2": ["2025", "2027", "31"], "pct1": ["18.4", "12.5", "5.9"], "cite1": ["4.2", "17", "12", "2025"], "neg1": ["45000"],
       "unc2": ["15"], "tech2": ["250"], "long1": ["4850000000", "4120000000", "22.5", "31.8", "7.3", "41", "2025"],
       "long2": ["1200", "85", "1150", "14", "2026", "50"]}
scripts = {s["id"]: s for s in json.load(open(ROOT / "bench/tts_scripts.json"))}
src = ["kokoro_model_quantized_af_heart", "pocketpy_english_18m_2026-10_marius"]
out = ROOT / "samples/stt_synth"; out.mkdir(parents=True, exist_ok=True); rows = []
for d in src:
    for sid, s in scripts.items():
        w = ROOT / "samples/raw" / d / f"{sid}.wav"
        if not w.exists(): continue
        x, sr = sf.read(w, dtype="float32"); x = x if x.ndim == 1 else x.mean(1)
        y = ss.resample_poly(x, 16000, sr).astype(np.float32); o = out / f"{d}__{sid}.wav"; sf.write(o, y, 16000)
        rows.append(dict(id=f"{d}__{sid}", wav=str(o.relative_to(ROOT)), ref=s["text"], numbers=ann.get(sid, []), tags=["synthetic", s["cat"]], spk=d))
(ROOT / "bench/manifests").mkdir(exist_ok=True)
with open(ROOT / "bench/manifests/synth.jsonl", "w") as f:
    for r in rows: f.write(json.dumps(r) + "\n")
print(len(rows), "items")
