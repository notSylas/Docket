"""Kitten and Chatterbox voices behind the same protocol as `pocket-tts serve` (--tts kitten-mini|chatterbox-nano|chatterbox-turbo).
Sentences are synthesized one at a time; these engines cannot abandon a sentence already being generated."""
import argparse, json, pathlib, re, struct, sys, urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]


def engine(name: str, voice: str):
    """-> (synth(text) -> float32 array, sample_rate)"""
    if name == "kitten-mini":
        from kittenml.kittentts2_tiny import KittenTTS2Tiny
        d = ROOT / "models/kitten2-mini"
        m = KittenTTS2Tiny.__new__(KittenTTS2Tiny)
        m._resolved = (str(d), None, json.loads((d / "config.json").read_text()))
        m.__init__(str(d))
        return lambda t: m.generate(t, voice=voice), m.sample_rate
    if name in ("chatterbox-nano", "chatterbox-turbo"):
        import torch
        sys.path.insert(0, str(next((ROOT / "build/chatterbox-src").iterdir()) / "src"))
        from chatterbox.tts_turbo import ChatterboxTurboTTS
        torch.set_num_threads(8)
        m = ChatterboxTurboTTS.from_local(ROOT / f"models/{name}", "cpu", nano=name.endswith("nano"))
        if voice != "builtin":
            m.prepare_conditionals(str(ROOT / f"models/voice_refs/{voice}.wav"))
        return lambda t: m.generate(t).squeeze(0).numpy().astype(np.float32), m.sr
    raise SystemExit(f"unknown engine {name}")


a = argparse.ArgumentParser()
a.add_argument("engine")
a.add_argument("voice")
a.add_argument("--port", type=int, required=True)
args = a.parse_args()
synth, RATE = engine(args.engine, args.voice)
HEADER = b"RIFF\xff\xff\xff\xffWAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, RATE, RATE * 2, 2, 16) + b"data\xff\xff\xff\xff"
assert RATE == 24000, "the runtime expects 24 kHz"
synth("Ready.")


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
            self.wfile.write(HEADER)
            for sentence in re.split(r"(?<=[.!?])\s+", text.strip()):
                self.wfile.write((np.clip(synth(sentence), -1, 1) * 32767).astype("<i2").tobytes())
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError):
            pass


HTTPServer(("127.0.0.1", args.port), H).serve_forever()
