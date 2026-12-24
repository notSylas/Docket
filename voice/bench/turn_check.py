"""Smart Turn on the synthetic control sentences: whole sentence + 500 ms quiet (should be complete) against the same
sentence cut mid-way + 500 ms quiet (should be incomplete). Synthetic voices: not a measure of real hesitation."""
import json, pathlib, sys, time
import numpy as np, soundfile as sf
from scipy.signal import resample_poly

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from turn_server import load, complete_probability

m = load()
quiet = np.zeros(8000, np.float32)
rows = []
for p in sorted((ROOT / "samples/stt_controls").glob("*/*.wav")):
    x, sr = sf.read(p, dtype="float32")
    x = resample_poly(x, 16000, sr).astype(np.float32)
    voiced = np.flatnonzero(np.abs(x) > 0.02)
    x = x[voiced[0]:voiced[-1]]
    t0 = time.perf_counter()
    whole = complete_probability(m, np.concatenate([x, quiet]))
    ms = (time.perf_counter() - t0) * 1000
    cut = complete_probability(m, np.concatenate([x[: int(len(x) * 0.55)], quiet]))
    rows.append((whole, cut, ms))
w, c, ms = map(np.array, zip(*rows))
out = {"sentences": len(rows), "complete_recognized": int((w > 0.5).sum()), "cut_recognized_as_unfinished": int((c <= 0.5).sum()),
       "median_ms": round(float(np.median(ms)), 1)}
(ROOT / "results/turn_check.json").write_text(json.dumps(out))
print(out)
