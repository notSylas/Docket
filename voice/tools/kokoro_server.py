"""Experimental fallback: Kokoro behind the same protocol as `pocket-tts serve` (form POST /tts -> streaming WAV).
Loads phonemizer/espeak-ng (GPL-3.0); see REPORT.md before any redistribution. Cannot abort a chunk in progress."""
import argparse, asyncio, pathlib, struct, sys, urllib.parse
import numpy as np, onnxruntime as ort
from kokoro_onnx import Kokoro

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import local_server as ls

ROOT = pathlib.Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser(); ap.add_argument("--port", type=int, required=True); ap.add_argument("--voice", default="af_heart"); ap.add_argument("--speed", type=float, default=1.0)
a = ap.parse_args()
so = ort.SessionOptions(); so.intra_op_num_threads = 8
tts = Kokoro.from_session(ort.InferenceSession(str(ROOT / "models/kokoro/model.onnx"), sess_options=so,
                                               providers=["CPUExecutionProvider"]), str(ROOT / "models/kokoro/voices.npz"))
HEADER = b"RIFF\xff\xff\xff\xffWAVEfmt " + struct.pack("<IHHIIHH", 16, 1, 1, 24000, 48000, 2, 16) + b"data\xff\xff\xff\xff"


def pieces(text):
    stream = tts.create_stream(text, voice=a.voice, speed=min(2.0, max(0.5, a.speed)), lang="en-us").__aiter__()
    loop = asyncio.new_event_loop()
    try:
        while True:
            try:
                samples, _ = loop.run_until_complete(stream.__anext__())
            except StopAsyncIteration:
                return
            yield (np.clip(samples, -1, 1) * 32767).astype("<i2").tobytes()
    finally:
        loop.close()


class H(ls.Handler):
    max_body = 64 * 1024

    def do_POST(self):
        body = self.body()
        if body is None:
            return
        text = urllib.parse.parse_qs(body.decode())["text"][0]
        with self.server.work:
            self.stream_audio(HEADER, pieces(text))


ls.Server(a.port, H).serve_forever()
