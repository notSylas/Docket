"""Parakeet TDT 0.6B v2 INT8 (CC-BY-4.0, NVIDIA) through sherpa-onnx, answering like whisper-server's /inference."""
import argparse, io, json, pathlib, sys

import sherpa_onnx, soundfile as sf

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
import local_server as ls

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

    class H(ls.Handler):
        max_body = 4 << 20                  # two minutes of 16 kHz 16-bit mono

        def do_POST(self):
            body = self.body()
            if body is None:
                return
            start = body.index(b"RIFF")
            end = body.rindex(b"\r\n--")
            with self.server.work:
                if self.client_left():      # superseded while it waited
                    return
                out = json.dumps({"text": transcribe(rec, body[start:end])}).encode()
            self.reply(200, out)

    ls.Server(port, H, workers=2).serve_forever()    # may serve both as recogniser and as checker
