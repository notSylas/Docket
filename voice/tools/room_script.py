"""Build a timed recording for `docket-voice-rd talk --input-wav` from a small script. Run with .venv (Kokoro).
  python tools/room_script.py script.json out.wav     script: [[start_seconds, "text", ...pause_s, "more text"], ...]
The voice is synthetic (Kokoro am_michael): it exercises the path, it says nothing about recognising a person."""
import json, pathlib, sys, wave

import numpy as np
from kokoro_onnx import Kokoro

ROOT = pathlib.Path(__file__).resolve().parents[1]


def main():
    k = Kokoro(str(ROOT / "models/kokoro/model.onnx"), str(ROOT / "models/kokoro/voices.npz"))

    def say(text):
        x, rate = k.create(text, voice="am_michael", lang="en-us")
        x = np.asarray(x, np.float32)
        loud = np.flatnonzero(np.abs(x) > 0.01)
        x = x[loud[0]: loud[-1] + 1]
        n = int(len(x) * 16000 / rate)
        return np.interp(np.arange(n) * rate / 16000, np.arange(len(x)), x).astype(np.float32) * 0.8

    items = json.loads(pathlib.Path(sys.argv[1]).read_text())
    track = np.zeros(16000 * 200, np.float32)
    end = 0
    for start, *parts in items:
        at = int(start * 16000)
        for p in parts:
            if isinstance(p, (int, float)):
                at += int(p * 16000)
                continue
            x = say(p)
            track[at: at + len(x)] += x
            at += len(x)
        print(f"{start:6.1f} - {at / 16000:6.1f}  {parts}")
        end = max(end, at)
    with wave.open(sys.argv[2], "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes((np.clip(track[:end + 16000], -1, 1) * 32767).astype("<i2").tobytes())


if __name__ == "__main__":
    main()
