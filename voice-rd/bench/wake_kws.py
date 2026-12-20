"""REJECTED candidate, kept for the comparison in bench/wake_eval.py (misses most phrases on voices it was not tuned on).
Wake-phrase spotting with sherpa-onnx (Apache-2.0), CPU, one finished utterance at a time. Nothing is stored or transcribed.
POST /inference with a WAV file -> {"detected": bool, "keyword_end_s": float, "speech_after": bool}"""
import pathlib, tempfile

import numpy as np, sentencepiece, sherpa_onnx, soundfile as sf

ROOT = pathlib.Path(__file__).resolve().parents[1]
M = ROOT / "models/kws/sherpa-onnx-kws-zipformer-gigaspeech-3.3M-2024-01-01"
# Tuned on synthetic speech only (bench/wake_eval.py); re-tune with real recordings.
SCORE, THRESHOLD = 2.0, 0.05


def phrases() -> list[str]:
    return ["Hey Kivan", "Hey Kiv On", "Hey Keyvon", "Hey Kivon"]


def load(words=None, score=SCORE, threshold=THRESHOLD):
    sp = sentencepiece.SentencePieceProcessor(model_file=str(M / "bpe.model"))
    f = tempfile.NamedTemporaryFile("w", suffix=".txt", delete=False)
    f.write("".join(" ".join(sp.encode(w.upper(), out_type=str)) + "\n" for w in words or phrases()))
    f.close()
    part = "epoch-12-avg-2-chunk-16-left-64.onnx"
    k = sherpa_onnx.KeywordSpotter(tokens=str(M / "tokens.txt"), encoder=str(M / f"encoder-{part}"), decoder=str(M / f"decoder-{part}"),
                                   joiner=str(M / f"joiner-{part}"), keywords_file=f.name, num_threads=2,
                                   keywords_score=score, keywords_threshold=threshold, provider="cpu")
    pathlib.Path(f.name).unlink()
    return k


def spot(k, audio: np.ndarray) -> dict:
    """`audio`: 16 kHz mono."""
    s = k.create_stream()
    s.accept_waveform(16000, np.concatenate([audio, np.zeros(8000, np.float32)]))
    s.input_finished()
    while k.is_ready(s):
        k.decode_stream(s)
        r = k.keyword_spotter.get_result(s)
        if r.keyword:
            end = float(r.timestamps[-1]) + 0.16 if r.timestamps else len(audio) / 16000
            # only a phrase near the start counts: a name mentioned mid-sentence is not a wake-up
            if r.timestamps and r.timestamps[0] > 1.5:
                break
            rest = audio[int(end * 16000):]
            frames = [np.sqrt(np.mean(rest[i:i + 512] ** 2)) for i in range(0, len(rest) - 511, 512)]
            loud = 0.15 * np.percentile(np.abs(audio), 99)
            return {"detected": True, "keyword_end_s": round(end, 2), "speech_after": sum(f > loud for f in frames) >= 10}
    return {"detected": False, "keyword_end_s": 0.0, "speech_after": False}

