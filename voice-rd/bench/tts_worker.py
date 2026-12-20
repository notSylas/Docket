"""One engine, one process. Emits one JSON line per (script, repeat) plus a summary line.
Usage: tts_worker.py ENGINE VARIANT VOICE [--repeats N] [--out DIR] [--raw] [--cancel]
Engines: kokoro (variant: model|model_quantized), pocket_py (variant: english_2026-10 ...), qwen (variant: 0.6B)
Always sets HF_HUB_OFFLINE=1 semantics via env by the driver, so a load that needs the network fails loudly.
"""
import argparse, json, os, sys, time, resource, threading, pathlib, asyncio
import numpy as np, soundfile as sf, psutil
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from speech_norm import normalize, verify

ap = argparse.ArgumentParser()
ap.add_argument("engine"); ap.add_argument("variant"); ap.add_argument("voice")
ap.add_argument("--repeats", type=int, default=3); ap.add_argument("--out", default=None)
ap.add_argument("--raw", action="store_true", help="feed raw text (digits) instead of normalized speech text")
ap.add_argument("--cancel", action="store_true"); ap.add_argument("--threads", type=int, default=8)
ap.add_argument("--only", default=None, help="comma list of script ids")
a = ap.parse_args()
scripts = json.load(open(ROOT / "bench/tts_scripts.json"))
if a.only: scripts = [s for s in scripts if s["id"] in a.only.split(",")]
proc = psutil.Process()
def emit(**k): print(json.dumps(k), flush=True)

def prep(text):
    if a.raw: return text, []
    sp, led = normalize(text); iss = verify(text, sp, led)
    return sp, iss

# ------------------------------------------------------------- engines: each yields float32 mono chunks
t0 = time.perf_counter()
if a.engine == "kokoro":
    import onnxruntime as ort
    from kokoro_onnx import Kokoro
    so = ort.SessionOptions(); so.intra_op_num_threads = a.threads
    sess = ort.InferenceSession(str(ROOT / f"models/kokoro/{a.variant}.onnx"), sess_options=so, providers=["CPUExecutionProvider"])
    k = Kokoro.from_session(sess, str(ROOT / "models/kokoro/voices.npz")); SR = 24000
    load_s = time.perf_counter() - t0
    def stream(text, cancel_evt):
        async def run():
            async for samples, sr in k.create_stream(text, voice=a.voice, speed=1.0, lang="en-us"):
                yield samples.astype(np.float32)
        loop = asyncio.new_event_loop()
        agen = run()
        try:
            while True:
                if cancel_evt.is_set(): loop.run_until_complete(agen.aclose()); return
                try: yield loop.run_until_complete(agen.__anext__())
                except StopAsyncIteration: return
        finally: loop.close()
elif a.engine == "pocket_py":
    import torch; torch.set_num_threads(a.threads)
    from pocket_tts import TTSModel
    m = TTSModel.load_model(language=a.variant); SR = m.sample_rate
    st = m.get_state_for_audio_prompt(a.voice)
    load_s = time.perf_counter() - t0
    def stream(text, cancel_evt):
        for ch in m.generate_audio_stream(st, text, stop=cancel_evt):
            yield ch.detach().cpu().numpy().astype(np.float32).reshape(-1)
elif a.engine == "qwen":
    exec(open(ROOT / "bench/qwen_adapter.py").read())   # defines stream, SR, load_s
else:
    sys.exit("unknown engine")

emit(event="loaded", engine=a.engine, variant=a.variant, voice=a.voice, load_s=round(load_s, 3), rss_mb=round(proc.memory_info().rss/1e6, 1))
outdir = pathlib.Path(a.out) if a.out else None
if outdir: outdir.mkdir(parents=True, exist_ok=True)
for rep in range(a.repeats + 1):          # rep 0 = warm-up (reported separately as 'first_call')
    for s in scripts:
        text, issues = prep(s["text"])
        if issues and not a.raw:
            emit(event="skipped_unverified", id=s["id"], issues=issues); continue
        ev = threading.Event(); cpu0 = proc.cpu_times(); w0 = time.perf_counter()
        chunks, first = [], None; gaps = []; last = None
        for ch in stream(text, ev):
            now = time.perf_counter()
            if first is None: first = now - w0
            chunks.append(ch); last = now
        wall = time.perf_counter() - w0; cpu1 = proc.cpu_times()
        audio = np.concatenate(chunks) if chunks else np.zeros(1, np.float32); dur = len(audio) / SR
        # underrun simulation: playback starts at first chunk; a chunk is late if cumulative audio played < time elapsed
        t_play0 = None; buf = 0.0; under = 0; ctimes = []
        emit(event="utt", id=s["id"], cat=s["cat"], rep=rep, warm=rep > 0, first_audio_s=round(first or -1, 4),
             wall_s=round(wall, 4), audio_s=round(dur, 3), rtf=round(wall / dur, 4) if dur else None,
             cpu_s=round((cpu1.user + cpu1.system) - (cpu0.user + cpu0.system), 3), n_chunks=len(chunks),
             rss_mb=round(proc.memory_info().rss/1e6, 1), chars=len(text))
        if outdir and rep == 1:
            sf.write(outdir / f"{s['id']}.wav", audio, SR)
        # streaming continuity: replay chunk arrival vs playout
    if a.cancel and rep >= 1:
        # timer-based cancel: fire 300 ms after generation starts (usually while the next chunk is in flight), then
        # measure time until the generator actually stops producing audio. Engines that cannot interrupt an
        # in-flight chunk (Kokoro ONNX run, Qwen generate()) show that remaining compute time honestly.
        txt = next(prep(x["text"])[0] for x in scripts if x["id"] == "long1") if any(x["id"] == "long1" for x in scripts) else prep(scripts[-1]["text"])[0]
        ev = threading.Event(); mark = {}
        def fire(): mark["t"] = time.perf_counter(); ev.set()
        tm = threading.Timer(0.3, fire); tm.start(); n = 0
        for ch in stream(txt, ev): n += 1
        tend = time.perf_counter(); tm.cancel()
        emit(event="cancel", rep=rep, cancel_to_stop_ms=round((tend - mark["t"]) * 1000, 2) if "t" in mark else None,
             chunks_before_stop=n, fired="t" in mark)
emit(event="summary", peak_rss_mb=round(resource.getrusage(resource.RUSAGE_SELF).ru_maxrss/1024, 1), sr=SR)
