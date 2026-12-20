"""Does Silero's carried-over state hide quiet speech? Loud speech, then room noise for a gap, then quieter speech."""
import sys, numpy as np, soundfile as sf, onnxruntime as ort
from scipy.signal import resample_poly

db = lambda x: 20 * np.log10(max(np.sqrt(np.mean(x ** 2)), 1e-9))


def load(p):
    x, r = sf.read(p, dtype="float32", always_2d=True)
    x = x.mean(1)
    return resample_poly(x, 16000, r).astype(np.float32) if r != 16000 else x


s = ort.InferenceSession("models/silero_vad.onnx", providers=["CPUExecutionProvider"])


def run(x, state, reset_after=0):  # reset_after: the runtime's policy, in quiet frames
    h, c = state
    out = []
    quiet = 0
    for i in range(0, len(x) - 511, 512):
        p, h, c = s.run(None, {"x": x[None, i:i + 512], "h": h, "c": c})
        out.append(float(p.ravel()[0]))
        quiet = quiet + 1 if out[-1] < 0.15 else 0
        if reset_after and quiet >= reset_after:
            (h, c), quiet = zero(), 0
    return np.array(out), (h, c)


zero = lambda: (np.zeros((2, 1, 64), np.float32), np.zeros((2, 1, 64), np.float32))
room = load("sessions/mic/ambient_d07.wav")[8000:]
at = lambda y, level: (y * 10 ** ((level - db(y[np.abs(y) > 0.02])) / 20)).astype(np.float32)
voices = [load(f"samples/questions/{n}.wav") for n in ("gst_george", "interest_jane", "capital_jane", "plan_jane", "negation_george")]
print("quiet_level gap_s  detected/total utterances: carried-state | reset-before-listening | reset-after-1s-quiet")
for level in (-40, -45, -50, -55):
    for gap in (0.3, 2, 10, 60):
        carried = reset = auto = total = 0
        for loud in voices:
            _, state = run(at(loud, -15), zero())
            _, ruled = run(np.resize(room, int(16000 * gap)), state, 31)
            _, state = run(np.resize(room, int(16000 * gap)), state)
            for quiet in voices:
                q = at(quiet, level)
                q = q + np.resize(room, len(q))
                for name, st, k in (("c", state, 0), ("r", zero(), 0), ("a", ruled, 31)):
                    v, _ = run(q, st, k)
                    ok = any(v[i] >= 0.5 and v[i + 1] >= 0.5 for i in range(len(v) - 1))  # the endpointer's onset rule
                    carried += ok and name == "c"
                    reset += ok and name == "r"
                    auto += ok and name == "a"
                total += 1
        print(f"{level:>5} {gap:>6}   {carried:>2}/{total} | {reset}/{total} | {auto}/{total}")
