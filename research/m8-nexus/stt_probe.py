"""Does a vocabulary hint fix "data import" without making the recogniser say things nobody said? No microphone.
  .venv-kivon/bin/python -I stt_probe.py REPO FILES_WAV SCRATCH   -> research/m8-nexus/stt.json"""
import json, pathlib, re, sys, time, glob
import sherpa_onnx, soundfile as sf

repo, wav, scratch = map(pathlib.Path, sys.argv[1:])
V = repo / "voice-rd"; M = V / "models/sherpa-onnx-nemo-parakeet-tdt-0.6b-v2-int8"


def rec(hot=None, score=1.5, method="greedy_search"):
    extra = {}
    if hot:
        extra = dict(hotwords_file=str(hot), hotwords_score=score, modeling_unit="bpe", bpe_vocab=str(scratch / "bpe.vocab"))
    return sherpa_onnx.OfflineRecognizer.from_transducer(encoder=str(M / "encoder.int8.onnx"), decoder=str(M / "decoder.int8.onnx"),
        joiner=str(M / "joiner.int8.onnx"), tokens=str(M / "tokens.txt"), num_threads=8, model_type="nemo_transducer", decoding_method=method, **extra)


def say(r, path):
    audio, rate = sf.read(str(path), dtype="float32")
    s = r.create_stream(); s.accept_waveform(rate, audio); t = time.time(); r.decode_stream(s)
    res = s.result
    lp = list(getattr(res, "ys_log_probs", []) or [])
    return res.text.strip(), (round(min(lp), 2) if lp else None), time.time() - t


norm = lambda t: re.sub(r"[^a-z0-9' ]", " ", t.lower()).split()


def errors(ref, hyp):
    a, b = norm(ref), norm(hyp)
    d = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, y in enumerate(b, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (x != y))
    return d[-1], len(a)


# sherpa-onnx wants "piece score" lines; the model ships only its token list.
(scratch / "bpe.vocab").write_text("".join(f"{l.rsplit(' ', 1)[0]}\t0\n" for l in (M / "tokens.txt").read_text().splitlines() if not l.startswith("<")))
(scratch / "hot.txt").write_text("data import\ndeployment\nrollback notes\ndiscrepancy\nworkspace\nAtlas\nBeacon\nPriya\n")

prompts = dict(re.findall(r'\( (\w+) "(.*)" \)', (V / "data/arctic-indian/cmuarctic.data").read_text()))
clips = []
for d in ["ksp", "x_gka", "x_slp", "x_aup", "x_axb"]:
    found = sorted(glob.glob(str(V / f"data/arctic-indian/{d}/**/*.wav"), recursive=True))
    clips += [(p, prompts[pathlib.Path(p).stem]) for p in found[:16] if pathlib.Path(p).stem in prompts]

out = {"synthetic_request": {}, "arctic_clips": len(clips), "configs": {}}
for name, kw in {"greedy (current)": {}, "beam": dict(method="modified_beam_search"),
                 "beam+hints 1.5": dict(method="modified_beam_search", hot=scratch / "hot.txt"),
                 "beam+hints 3.0": dict(method="modified_beam_search", hot=scratch / "hot.txt", score=3.0)}.items():
    try:
        r = rec(**kw)
        text, low, _ = say(r, wav)
        e = n = 0; spent = 0.0; invented = 0
        for p, ref in clips:
            hyp, _, s = say(r, p); a, b = errors(ref, hyp); e += a; n += b; spent += s
            invented += sum(1 for h in ["data import", "deployment", "rollback", "discrepancy", "workspace", "atlas", "beacon", "priya"] if h in hyp.lower() and h not in ref.lower())
        out["synthetic_request"][name] = {"text": text, "lowest_token_logprob": low}
        out["configs"][name] = {"wer": round(e / n, 4), "errors": e, "words": n, "hint_words_nobody_said": invented, "mean_decode_ms": round(1000 * spent / len(clips))}
    except Exception as ex:
        out["configs"][name] = {"failed": f"{type(ex).__name__}: {ex}"[:300]}
    print(name, out["configs"][name], out["synthetic_request"].get(name), flush=True)
(repo / "research/m8-nexus/stt.json").write_text(json.dumps(out, indent=1))
