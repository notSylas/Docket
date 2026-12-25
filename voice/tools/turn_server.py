"""Has the speaker finished? Smart Turn v3.2 (BSD-2-Clause, pipecat-ai), 8 MB, CPU. POST /inference with a WAV file."""
import argparse, io, json, pathlib, sys

import numpy as np, onnxruntime as ort, soundfile as sf
from transformers import WhisperFeatureExtractor

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import local_server as ls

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

    class H(ls.Handler):
        max_body = 4 << 20

        def do_POST(self):
            body = self.body()
            if body is None:
                return
            audio, _ = sf.read(io.BytesIO(body[body.index(b"RIFF"):]), dtype="float32")
            with self.server.work:
                if self.client_left():
                    return
                out = json.dumps({"complete": complete_probability(model, audio)}).encode()
            self.reply(200, out)

    ls.Server(port, H).serve_forever()
