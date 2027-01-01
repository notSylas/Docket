"""Has the speaker finished? Smart Turn v3.2 (BSD-2-Clause, pipecat-ai), 8 MB, CPU. POST /inference with a WAV file."""
import argparse, io, json, pathlib, sys

import numpy as np, onnxruntime as ort, soundfile as sf

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import local_server as ls

M = pathlib.Path(__file__).resolve().parents[1] / "models/smart-turn/smart-turn-v3.2-cpu.onnx"


def _mel_filters(bins=80, fft=400, rate=16000):
    """Triangular filters on the Slaney mel scale, each of unit area, as Whisper uses."""
    def mel(f):
        return np.where(f < 1000, f * 3 / 200, 15 + np.log(np.maximum(f, 1e-9) / 1000) * 27 / np.log(6.4))

    def hz(m):
        return np.where(m < 15, m * 200 / 3, 1000 * np.exp((m - 15) * np.log(6.4) / 27))

    edges = hz(np.linspace(0, mel(np.float64(rate / 2)), bins + 2))
    f = np.linspace(0, rate / 2, fft // 2 + 1)
    up = (f[None] - edges[:-2, None]) / np.diff(edges)[:-1, None]
    down = (edges[2:, None] - f[None]) / np.diff(edges)[1:, None]
    return np.maximum(0, np.minimum(up, down)) * (2 / (edges[2:] - edges[:-2]))[:, None]


_FILTERS, _WINDOW = _mel_filters(), np.hanning(401)[:-1]


def features(audio):
    """Whisper's log-mel input, (1, 80, frames), in NumPy alone: transformers would bring PyTorch and about 200 MB with it."""
    x = (audio - audio.mean()) / np.sqrt(audio.var() + 1e-7)
    x = np.pad(x.astype(np.float64), 200, mode="reflect")
    frames = np.lib.stride_tricks.sliding_window_view(x, 400)[::160][:-1]
    power = np.abs(np.fft.rfft(frames * _WINDOW, axis=1)) ** 2
    m = np.log10(np.maximum(_FILTERS @ power.T, 1e-10))
    m = np.maximum(m, m.max() - 8.0)
    return ((m + 4.0) / 4.0)[None].astype(np.float32)


def load():
    so = ort.SessionOptions()
    so.intra_op_num_threads = 2
    return ort.InferenceSession(str(M), so, providers=["CPUExecutionProvider"])


def complete_probability(model, audio):
    """`audio`: 16 kHz mono. The model judges the last 8 seconds."""
    audio = audio[-8 * 16000:]
    audio = np.concatenate([np.zeros(8 * 16000 - len(audio), np.float32), audio])  # speech sits at the END of the window
    return float(model.run(None, {"input_features": features(audio)})[0].reshape(-1)[0])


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
