"""STT benchmark worker. Manifest: JSONL {id, wav, ref, spk?, tags?}. Systems:
  whisper:<model.bin>      whisper.cpp CLI, offline utterance (final-latency = process wall - model load estimate not removed; reported raw)
  zip:<dir>                sherpa-onnx streaming Zipformer, chunked feed, partial + final latencies, endpointing
  hybrid:<dir>:<model.bin> zipformer partials, then whisper on the endpointed segment as the final transcript
Latency definitions (audio fed in real time is NOT simulated; we feed 100ms chunks as fast as possible and also
report 'rt_equiv' = wall / audio duration):
  first_partial_audio_s : audio position (seconds of audio consumed) when the first non-empty partial appeared
  final_latency_s       : wall time from last audio sample fed to final transcript available
"""
import argparse, json, subprocess, sys, time, pathlib, re, tempfile, os
import numpy as np, soundfile as sf, psutil
ROOT = pathlib.Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser(); ap.add_argument("system"); ap.add_argument("manifest"); ap.add_argument("--threads", type=int, default=8)
ap.add_argument("--out", required=True); a = ap.parse_args()
WCLI = ROOT / "bin/whisper-cli"

def load_wav16(p):
    x, sr = sf.read(p, dtype="float32", always_2d=True); x = x.mean(1)
    if sr != 16000:
        import scipy.signal as ss  # only if needed
        x = ss.resample_poly(x, 16000, sr).astype(np.float32)
    return x

def run_whisper(model, wav_path, prompt=None):
    t = time.perf_counter()
    cmd = [str(WCLI), "-m", str(model), "-f", wav_path, "-t", str(a.threads), "-nt", "-np", "-l", "en"]
    if prompt: cmd += ["--prompt", prompt]
    r = subprocess.run(cmd, capture_output=True, text=True)
    txt = " ".join(l.strip() for l in r.stdout.splitlines() if l.strip())
    return txt, time.perf_counter() - t

kind = a.system.split(":")[0]
PROMPT = None
if kind == "whisperp":   # whisper with domain vocabulary prompt (initial_prompt biasing)
    kind = "whisper"; a.system = a.system.replace("whisperp:", "whisper:", 1)
    PROMPT = "Indian business and finance vocabulary: lakh, crore, rupees, paise, GST, GSTIN, PAN, TDS, FY, invoice, Rs."
if kind in ("zip", "hybrid"):
    import sherpa_onnx
    d = pathlib.Path(a.system.split(":")[1]); suf = "-epoch-99-avg-1-chunk-16-left-128.int8.onnx" if "2023-06-26" in str(d) else "-epoch-99-avg-1.int8.onnx"
    rec = sherpa_onnx.OnlineRecognizer.from_transducer(tokens=str(d/"tokens.txt"), encoder=str(d/("encoder"+suf)), decoder=str(d/("decoder"+suf)),
        joiner=str(d/("joiner"+suf)), num_threads=min(a.threads, 4), sample_rate=16000, feature_dim=80, enable_endpoint_detection=True,
        rule1_min_trailing_silence=2.4, rule2_min_trailing_silence=0.8, rule3_min_utterance_length=300)
whisper_model = a.system.split(":")[-1] if kind in ("whisper", "hybrid") else None
proc = psutil.Process(); out = open(a.out, "w")
for line in open(a.manifest):
    m = json.loads(line); x = load_wav16(m["wav"]); dur = len(x) / 16000
    row = dict(id=m["id"], spk=m.get("spk"), tags=m.get("tags"), audio_s=round(dur, 3), system=("whisperp:" if PROMPT else "")+a.system.replace("whisper:","",1) if PROMPT else a.system, ref=m["ref"])
    c0 = proc.cpu_times(); w0 = time.perf_counter()
    if kind == "whisper":
        txt, wall = run_whisper(whisper_model, m["wav"], PROMPT)
        row.update(hyp=txt, final_latency_s=round(wall, 3), first_partial_audio_s=None, prompted=bool(PROMPT))
    else:
        st = rec.create_stream(); first_partial = None; fed = 0; step = 1600  # 100 ms
        w_feed0 = time.perf_counter(); endpoint_audio = None; last_text = ""
        for i in range(0, len(x), step):
            st.accept_waveform(16000, x[i:i+step]); fed = min(len(x), i + step)
            while rec.is_ready(st): rec.decode_stream(st)
            t_ = rec.get_result(st)
            t_ = t_ if isinstance(t_, str) else t_.text
            if t_ and first_partial is None: first_partial = (fed / 16000, time.perf_counter() - w_feed0)
            if rec.is_endpoint(st) and t_ and endpoint_audio is None: endpoint_audio = fed / 16000
            last_text = t_ or last_text
        t_end_feed = time.perf_counter()
        st.accept_waveform(16000, np.zeros(8000, dtype=np.float32)); st.input_finished()
        while rec.is_ready(st): rec.decode_stream(st)
        res = rec.get_result(st); ztxt = res if isinstance(res, str) else res.text
        zfinal = time.perf_counter() - t_end_feed
        row.update(zip_hyp=ztxt, first_partial_audio_s=round(first_partial[0], 3) if first_partial else None,
                   first_partial_wall_s=round(first_partial[1], 3) if first_partial else None, endpoint_audio_s=endpoint_audio)
        if kind == "zip":
            row.update(hyp=ztxt, final_latency_s=round(zfinal, 3))
        else:
            txt, wwall = run_whisper(whisper_model, m["wav"])
            row.update(hyp=txt, final_latency_s=round(zfinal + wwall, 3), whisper_final_s=round(wwall, 3))
    c1 = proc.cpu_times(); ch = psutil.Process().children()
    row["rt_equiv"] = round((time.perf_counter() - w0) / dur, 3)
    out.write(json.dumps(row) + "\n"); out.flush()
