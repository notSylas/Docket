"""Streaming recognisers on the held-out Indian-English sentences, fed in 100 ms pieces as a microphone would.

Reports word error rate of the streaming final, time of the first visible words, how often shown words are later changed,
whether the opening word survives, compute per second of audio and the flush time after the last piece. No microphone.
  python tools/stream_eval.py MODEL_DIR [--per-speaker N] [--threads T]
"""
import argparse, json, pathlib, statistics, sys, time

import numpy as np
import sherpa_onnx

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent))
from stt_eval import SPEAKERS, ROOT, edits, read_wav, refs, wav_path, words


def load(d: pathlib.Path, threads: int):
    part = lambda stem: str(next(d.glob(f"{stem}*.onnx")))
    return sherpa_onnx.OnlineRecognizer.from_transducer(
        tokens=str(d / "tokens.txt"), encoder=part("encoder"), decoder=part("decoder"), joiner=part("joiner"),
        num_threads=threads, sample_rate=16000, feature_dim=80, decoding_method="greedy_search")


def run(rec, x):
    """(final text, [(audio seconds, text shown)], compute seconds, flush seconds)"""
    s = rec.create_stream()
    shown, spent = [], 0.0
    for i in range(0, len(x), 1600):
        t = time.time()
        s.accept_waveform(16000, x[i:i + 1600])
        while rec.is_ready(s):
            rec.decode_stream(s)
        text = rec.get_result(s)
        spent += time.time() - t
        if text and (not shown or text != shown[-1][1]):
            shown.append(((i + 1600) / 16000, text))
    t = time.time()
    s.accept_waveform(16000, np.zeros(16000, np.float32))   # tail padding, then end of input
    s.input_finished()
    while rec.is_ready(s):
        rec.decode_stream(s)
    final = rec.get_result(s)
    flush = time.time() - t
    return final, shown, spent + flush, flush


def main():
    a = argparse.ArgumentParser()
    a.add_argument("model")
    a.add_argument("--per-speaker", type=int, default=16)
    a.add_argument("--threads", type=int, default=4)
    args = a.parse_args()
    d = pathlib.Path(args.model)
    t = time.time()
    rec = load(d, args.threads)
    load_s = time.time() - t
    ref = refs()
    errs = total = opening = n = revised = updates = 0
    firsts, flushes, rtfs = [], [], []
    for spk in SPEAKERS:
        ids = [u for u in sorted(ref) if "arctic_a0101" <= u <= "arctic_a0148" and wav_path(spk, u) and wav_path(spk, u).is_file()][: args.per_speaker]
        for u in ids:
            x = read_wav(wav_path(spk, u))
            final, shown, spent, flush = run(rec, x)
            r, h = words(ref[u]), words(final)
            errs, total, n = errs + edits(r, h), total + len(r), n + 1
            opening += bool(h) and r[0] == h[0]
            voiced = np.flatnonzero(np.abs(x) > 0.02)
            if shown:
                firsts.append(shown[0][0] - (voiced[0] / 16000 if len(voiced) else 0))
            for (_, before), (_, after) in zip(shown, shown[1:]):
                updates += 1
                b, c = words(before), words(after)
                revised += c[: max(0, len(b) - 1)] != b[: max(0, len(b) - 1)]   # the last word may still be completing
            flushes.append(flush)
            rtfs.append(spent / (len(x) / 16000))
    status = dict(l.split(":", 1) for l in open("/proc/self/status") if ":" in l)
    out = {"model": d.name, "utterances": n, "load_s": round(load_s, 1), "wer": round(errs / total, 4),
           "opening_word_kept": f"{opening}/{n}", "first_words_after_speech_s_p50": round(statistics.median(firsts), 2),
           "shown_words_later_changed": f"{revised}/{updates}", "compute_per_audio_second_p50": round(statistics.median(rtfs), 3),
           "flush_ms_p50": round(1000 * statistics.median(flushes)), "rss_mb": int(status["VmRSS"].split()[0]) // 1024}
    path = ROOT / "results/stream_eval.json"
    results = json.loads(path.read_text()) if path.is_file() else {}
    results[d.name] = out
    path.write_text(json.dumps(results, indent=1))
    print(json.dumps(out))


if __name__ == "__main__":
    main()
