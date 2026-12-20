"""Has the speaker finished? Smart Turn v3.2 (BSD-2-Clause, pipecat-ai), 8 MB, CPU. POST /inference with a WAV file."""
import argparse, io, json, pathlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import numpy as np, onnxruntime as ort, soundfile as sf
from transformers import WhisperFeatureExtractor

M = pathlib.Path(__file__).resolve().parents[1] / "models/smart-turn/smart-turn-v3.2-cpu.onnx"


def load():
    so = ort.SessionOptions()
    so.intra_op_num_threads = 2
    return ort.InferenceSession(str(M), so, providers=["CPUExecutionProvider"]), WhisperFeatureExtractor(chunk_length=8)


def complete_probability(model, audio):
    """`audio`: 16 kHz mono. The model judges the last 8 seconds."""
    session, features = model
    audio = audio[-8 * 16000:]
    audio = np.concatenate([np.zeros(8 * 16000 - len(audio), np.float32), audio])  # speech sits at the END of the window
    x = features(audio, sampling_rate=16000, return_tensors="np", padding="max_length", max_length=8 * 16000,
                 truncation=True, do_normalize=True).input_features.astype(np.float32)
    return float(session.run(None, {"input_features": x})[0].reshape(-1)[0])


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--port", type=int, required=True)
    port = a.parse_args().port
    model = load()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            audio, _ = sf.read(io.BytesIO(body[body.index(b"RIFF"):]), dtype="float32")
            out = json.dumps({"complete": complete_probability(model, audio)}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
