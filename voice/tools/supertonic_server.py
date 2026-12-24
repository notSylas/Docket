"""Supertonic 3 (ONNX, CPU) behind the same protocol as `pocket-tts serve`: POST text, a 24 kHz mono WAV stream back.
Run with .venv-supertonic. Clauses are synthesized one at a time, so speech starts before a long reply is finished and an
interrupted request stops at the next clause."""
import argparse, pathlib, re, struct, sys, urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
RATE, MAX_CLAUSE = 24000, 160


def clauses(text: str) -> list[str]:
    """Sentences, and long sentences cut at commas, semicolons or colons (never inside a number such as 12,000)."""
    out = []
    for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
        while len(sentence) > MAX_CLAUSE:
            cuts = [m.end() for m in re.finditer(r"[,;:]\s+", sentence) if 40 <= m.end() <= MAX_CLAUSE]
            if not cuts:
                break
            out.append(sentence[: cuts[-1]].strip())
            sentence = sentence[cuts[-1]:]
        if sentence.strip():
            out.append(sentence.strip())
    return out


def resample(x: np.ndarray, rate: int) -> np.ndarray:
    """Band-limited (FFT) resampling to the runtime's 24 kHz."""
    if rate == RATE or len(x) == 0:
        return x
    n = int(round(len(x) * RATE / rate))
    spec = np.fft.rfft(x)
    out = np.zeros(n // 2 + 1, dtype=spec.dtype)
    keep = min(len(spec), len(out))
    out[:keep] = spec[:keep]
    return np.fft.irfft(out, n).astype(np.float32) * (n / len(x))


def load(voice: str, speed: float, steps: int):
    from supertonic import TTS

    tts = TTS(model_dir=ROOT / "models/supertonic3", auto_download=False, intra_op_num_threads=8, inter_op_num_threads=1)
    style = tts.get_voice_style(voice)

    def synth(text: str) -> np.ndarray:
        wav, _ = tts.synthesize(text, voice_style=style, lang="en", speed=speed, total_steps=steps, silence_duration=0.15)
        x = np.asarray(wav, np.float32).reshape(-1)
        fade = min(len(x), 220)                      # 5 ms in and out, so clause joins do not click
        ramp = np.linspace(0, 1, fade, dtype=np.float32)
        x[:fade] *= ramp
        x[len(x) - fade:] *= ramp[::-1]
        return resample(x, tts.sample_rate)

    return synth


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--voice", default="F1")
    a.add_argument("--port", type=int, required=True)
    a.add_argument("--speed", type=float, default=1.0, help="speaking rate, 0.7 to 2.0 (1.0 = the model's natural 1.05)")
    a.add_argument("--steps", type=int, default=8)
    args = a.parse_args()
    synth = load(args.voice, min(2.0, max(0.7, 1.05 * args.speed)), args.steps)
    synth("Ready.")
    header = b"RIFF\xff\xff\xff\xffWAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE * 2, 2, 16) + b"data\xff\xff\xff\xff"

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.send_response(200)
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_POST(self):
            text = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())["text"][0]
            self.send_response(200)
            self.send_header("Content-Type", "audio/wav")
            self.end_headers()
            try:
                self.wfile.write(header)
                for part in clauses(text):
                    self.wfile.write((np.clip(synth(part), -1, 1) * 32767).astype("<i2").tobytes())
                    self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass

    HTTPServer(("127.0.0.1", args.port), H).serve_forever()


if __name__ == "__main__":
    main()
