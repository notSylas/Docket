"""Streaming recogniser for the live provisional text (Nemotron Speech Streaming 0.6B int8, sherpa-onnx, CPU).

POST /feed?utterance=N with the newly captured 16 kHz mono PCM16 as the body; the reply is the text heard so far in that
utterance. A new N starts a new utterance and drops the previous one, so only one stream is ever held. Nothing is stored.
The text is for showing only: the final transcript comes from the runtime's final recogniser."""
import argparse, json, pathlib, urllib.parse
from http.server import BaseHTTPRequestHandler, HTTPServer

import numpy as np
import sherpa_onnx

ROOT = pathlib.Path(__file__).resolve().parents[1]


def model_dir(root: pathlib.Path = ROOT) -> pathlib.Path | None:
    found = sorted((root / "models/streaming").glob("sherpa-onnx-nemotron-speech-streaming-en-0.6b-*"))
    return found[-1] if found else None


def load(d: pathlib.Path, threads: int = 4):
    part = lambda stem: str(next(d.glob(f"{stem}*.onnx")))
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=str(d / "tokens.txt"), encoder=part("encoder"), decoder=part("decoder"), joiner=part("joiner"),
        num_threads=threads, sample_rate=16000, feature_dim=80, decoding_method="greedy_search")


class Live:
    """One utterance at a time."""

    def __init__(self, recognizer):
        self.rec, self.utterance, self.stream = recognizer, None, None

    def feed(self, utterance: str, pcm16: bytes) -> str:
        if utterance != self.utterance:
            self.utterance, self.stream = utterance, self.rec.create_stream()
        x = np.frombuffer(pcm16[: len(pcm16) // 2 * 2], dtype="<i2").astype(np.float32) / 32768
        self.stream.accept_waveform(16000, x)
        while self.rec.is_ready(self.stream):
            self.rec.decode_stream(self.stream)
        return self.rec.get_result(self.stream).strip()


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--port", type=int, required=True)
    args = a.parse_args()
    d = model_dir()
    if d is None:
        raise SystemExit("no streaming model under models/streaming")
    live = Live(load(d))

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def reply(self, body: bytes):
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self):
            self.reply(b"")

        def do_POST(self):
            u = urllib.parse.parse_qs(urllib.parse.urlparse(self.path).query).get("utterance", ["0"])[0]
            text = live.feed(u, self.rfile.read(int(self.headers["Content-Length"])))
            self.reply(json.dumps({"text": text}).encode())

    HTTPServer(("127.0.0.1", args.port), H).serve_forever()


if __name__ == "__main__":
    main()
