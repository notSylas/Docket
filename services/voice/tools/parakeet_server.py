"""Parakeet TDT 0.6B v2 INT8 (CC-BY-4.0, NVIDIA) through sherpa-onnx, answering like whisper-server's /inference."""
import argparse, io, json, pathlib
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import sherpa_onnx, soundfile as sf

M = pathlib.Path(__file__).resolve().parents[1] / "models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"


def load(threads=8):
    return sherpa_onnx.OfflineRecognizer.from_transducer(
        encoder=str(M / "encoder.int8.onnx"), decoder=str(M / "decoder.int8.onnx"), joiner=str(M / "joiner.int8.onnx"),
        tokens=str(M / "tokens.txt"), num_threads=threads, model_type="nemo_transducer")


def transcribe(rec, wav_bytes):
    audio, rate = sf.read(io.BytesIO(wav_bytes), dtype="float32")
    s = rec.create_stream()
    s.accept_waveform(rate, audio)
    rec.decode_stream(s)
    return s.result.text.strip()


if __name__ == "__main__":
    a = argparse.ArgumentParser()
    a.add_argument("--port", type=int, required=True)
    port = a.parse_args().port
    rec = load()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *_):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()

        def do_POST(self):
            body = self.rfile.read(int(self.headers["Content-Length"]))
            start = body.index(b"RIFF")
            end = body.rindex(b"\r\n--")
            out = json.dumps({"text": transcribe(rec, body[start:end])}).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)

    ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
