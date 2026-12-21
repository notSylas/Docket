"""Replays recorded speech through the provisional-transcript mechanism (re-decode the last WINDOW seconds every STEP seconds)
with the same recognizer the runtime uses for previews (Parakeet), and reports what a user would have seen: update count,
decode time, how often the shown text kept the words it showed before (prefix stability), words lost off the front of a long
utterance, and agreement of the last preview with a full decode. File based; no audio device. Usage:
  python tools/partial_replay.py WAV [WAV ...] [--window 8] [--step 0.8] [--join] """
import argparse, pathlib, sys, time
import numpy as np, soundfile as sf
sys.path.insert(0, str(pathlib.Path(__file__).parent))
import parakeet_server as P


def load(path):
    a, r = sf.read(path, dtype="float32")
    a = a if a.ndim == 1 else a.mean(1)
    if r != 16000:
        n = int(len(a) * 16000 / r)
        a = np.interp(np.linspace(0, len(a) - 1, n), np.arange(len(a)), a).astype("float32")
    return a


def decode(rec, audio):
    s = rec.create_stream(); s.accept_waveform(16000, audio); rec.decode_stream(s)
    return s.result.text.strip()


def words(t): return t.lower().replace(",", "").replace(".", "").replace("?", "").split()


def replay(rec, audio, window, step):
    shown, times, prev = [], [], []
    stable = unstable = 0
    t = step
    total = len(audio) / 16000
    while t <= total + 1e-6:
        w = audio[max(0, int((t - window) * 16000)):int(t * 16000)]
        t0 = time.perf_counter(); text = decode(rec, w); dt = time.perf_counter() - t0
        times.append(dt); shown.append(text)
        cur = words(text)
        if prev:
            k = min(len(prev), len(cur))
            if cur[:k] == prev[:k] or (len(prev) and cur[: len(prev) - 1] == prev[:-1]):  # only the newest word may change
                stable += 1
            else:
                unstable += 1
        prev = cur
        t += step
    return shown, times, stable, unstable


if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("wavs", nargs="+"); ap.add_argument("--window", type=float, default=8)
    ap.add_argument("--step", type=float, default=0.8); ap.add_argument("--join", action="store_true", help="concatenate the clips (0.6 s apart) into one long utterance")
    a = ap.parse_args()
    rec = P.load(8)
    clips = [(pathlib.Path(w).name, load(w)) for w in a.wavs]
    if a.join:
        gap = np.zeros(int(0.6 * 16000), dtype="float32")
        clips = [("joined:" + "+".join(c[0] for c in clips), np.concatenate([x for _, c in clips for x in (c, gap)]))]
    for name, audio in clips:
        full = decode(rec, audio)
        shown, times, st, un = replay(rec, audio, a.window, a.step)
        fw, lw = words(full), words(shown[-1])
        lost = [w for w in fw if w not in lw]
        print(f"{name}: {len(audio)/16000:.1f}s  updates={len(shown)}  decode ms median={np.median(times)*1000:.0f} max={max(times)*1000:.0f}  "
              f"stable={st}/{st+un}  last-preview words lost vs full={len(lost)}/{len(fw)}")
        print("   first:", shown[0][:70]); print("   last :", shown[-1][:110]); print("   full :", full[:110])
