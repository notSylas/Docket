"""Build an anonymized blind-listening set. For each script id, every engine's WAV is loudness-normalised (RMS to -23 dBFS,
no clipping), copied to samples/blind/<item>/<random-code>.wav; the key (code -> engine) is written to
samples/blind/KEY.json which you should NOT open until you've scored. A scoring sheet CSV is generated.
Usage: make_blind_set.py SEED"""
import sys, json, random, pathlib, csv, numpy as np, soundfile as sf
ROOT = pathlib.Path(__file__).resolve().parents[1]; seed = int(sys.argv[1]) if len(sys.argv) > 1 else 7
rng = random.Random(seed); raw = ROOT / "samples/raw"; out = ROOT / "samples/blind"
engines = sys.argv[2].split(",") if len(sys.argv) > 2 else sorted(p.name for p in raw.iterdir() if p.is_dir())
only = set(sys.argv[3].split(",")) if len(sys.argv) > 3 else None
key = {}; rows = []
ids = sorted({w.stem for e in engines for w in (raw / e).glob("*.wav")} & (only or {w.stem for e in engines for w in (raw / e).glob("*.wav")}))
for sid in ids:
    cand = [e for e in engines if (raw / e / f"{sid}.wav").exists()]; rng.shuffle(cand)
    for e in cand:
        x, sr = sf.read(raw / e / f"{sid}.wav", dtype="float32"); x = x if x.ndim == 1 else x.mean(1)
        rms = float(np.sqrt(np.mean(x**2)) + 1e-9); g = 10 ** (-23 / 20) / rms; y = np.clip(x * g, -0.99, 0.99)
        code = "".join(rng.choice("abcdefghjkmnpqrstuvwxyz23456789") for _ in range(6))
        d = out / sid; d.mkdir(parents=True, exist_ok=True); sf.write(d / f"{code}.wav", y, sr, subtype="PCM_16")
        key[f"{sid}/{code}"] = e; rows.append([sid, code, "", "", "", "", "", "", ""])
json.dump(key, open(out / "KEY.json", "w"), indent=1)
with open(out / "scoring_sheet.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["script", "clip", "naturalness_1-5", "intelligibility_1-5", "rhythm_1-5", "numbers_correct_y/n", "omitted_or_repeated_words_y/n", "pronunciation_errors(text)", "notes"]); w.writerows(rows)
print(len(rows), "clips,", len(ids), "scripts,", len(engines), "engines; key in samples/blind/KEY.json (do not open until scored)")
