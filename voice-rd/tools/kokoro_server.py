"""Experimental fallback: Kokoro behind the same protocol as `pocket-tts serve` (form POST /tts -> streaming WAV).
Loads phonemizer/espeak-ng (GPL-3.0); see REPORT.md before any redistribution. Cannot abort a chunk in progress."""
import argparse, asyncio, pathlib, struct, urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer
import numpy as np, onnxruntime as ort
from kokoro_onnx import Kokoro

ROOT = pathlib.Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, required=True); ap.add_argument("--voice", default="af_heart"); ap.add_argument("--speed", type=float, default=1.0)
a = ap.parse_args()
so = ort.SessionOptions(); so.intra_op_num_threads = 8
tts = Kokoro.from_session(ort.InferenceSession(str(ROOT / "models/kokoro/model.onnx"), sess_options=so,
                                               providers=["CPUExecutionProvider"]), str(ROOT / "models/kokoro/voices.npz"))
HEADER = b"RIFF\xff\xff\xff\xffWAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 24000, 48000, 2, 16) + b"data\xff\xff\xff\xff"


class H(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        self.send_response(200); self.send_header("Content-Length", "0"); self.end_headers()

    def do_POST(self):
        text = urllib.parse.parse_qs(self.rfile.read(int(self.headers["Content-Length"])).decode())["text"][0]
        self.send_response(200); self.send_header("Content-Type", "audio/wav"); self.end_headers()

        async def run():
            self.wfile.write(HEADER)
            async for samples, _ in tts.create_stream(text, voice=a.voice, speed=min(2.0, max(0.5, a.speed)), lang="en-us"):
                self.wfile.write((np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()); self.wfile.flush()
        try:
            asyncio.run(run())
        except (BrokenPipeError, ConnectionResetError):
            pass


HTTPServer(("127.0.0.1", a.port), H).serve_forever()
