"""Streaming continuity: run a real streaming generation, record chunk arrival times, then simulate a playback device that starts
`prebuffer` seconds of audio after the first chunk arrives and consumes audio in real time. An UNDERRUN is any moment the play cursor
catches up with generated audio before generation finished. Reports underrun count and total stall time per utterance.
Usage: underrun_sim.py ENGINE VARIANT VOICE   (engine: kokoro | pocket_py)"""
import sys, time, json, threading, pathlib, numpy as np
ROOT = pathlib.Path(__file__).resolve().parents[1]; sys.path.insert(0, str(ROOT / "tools"))
from speech_norm import normalize, verify
eng, variant, voice = sys.argv[1:4]
scripts = [s for s in json.load(open(ROOT / "bench/tts_scripts.json")) if s["id"] in ("conv2", "cur1", "unc2", "long1", "long2")]
if eng == "kokoro":
    import asyncio, onnxruntime as ort
    from kokoro_onnx import Kokoro
    so = ort.SessionOptions(); so.intra_op_num_threads = 8
    k = Kokoro.from_session(ort.InferenceSession(str(ROOT / f"models/kokoro/{variant}.onnx"), sess_options=so, providers=["CPUExecutionProvider"]), str(ROOT / "models/kokoro/voices.npz")); SR = 24000
    def gen(text):
        loop = asyncio.new_event_loop(); ag = k.create_stream(text, voice=voice, speed=1.0, lang="en-us")
        try:
            while True:
                try: x, _ = loop.run_until_complete(ag.__anext__())
                except StopAsyncIteration: return
                yield len(x) / SR
        finally: loop.close()
else:
    import torch; torch.set_num_threads(8)
    from pocket_tts import TTSModel
    m = TTSModel.load_model(language=variant); SR = m.sample_rate; st = m.get_state_for_audio_prompt(voice)
    def gen(text):
        for ch in m.generate_audio_stream(st, text): yield ch.numel() / SR
def simulate(arr, durs, prebuf):
    """arr: arrival times (s from start), durs: audio seconds per chunk. returns (underruns, stall_s)"""
    have = 0.0; t_play = None; cursor = 0.0; under = 0; stall = 0.0; i = 0; n = len(arr); t = arr[0]
    # event simulation
    avail = []; tot = 0.0
    for a_, d in zip(arr, durs): tot += d; avail.append((a_, tot))
    start = next((a_ for a_, tt in avail if tt >= min(prebuf, tot)), avail[-1][0]); now = start; played = 0.0
    for a_, tt in avail:                       # play until next arrival; check starvation
        pass
    j = 0; now = start; played = 0.0; in_stall = False
    while played < tot - 1e-9:
        gen_so_far = max([tt for a_, tt in avail if a_ <= now] or [0.0])
        if played < gen_so_far - 1e-9:
            nxt = min([a_ for a_, tt in avail if a_ > now] or [1e18])
            run = min(gen_so_far - played, nxt - now) if nxt < 1e17 else gen_so_far - played
            now += run; played += run; in_stall = False
        else:
            nxt = min(a_ for a_, tt in avail if a_ > now)
            if not in_stall: under += 1; in_stall = True
            stall += nxt - now; now = nxt
    return under, stall
for rep in range(2):
    for s in scripts:
        sp, led = normalize(s["text"])
        if verify(s["text"], sp, led): continue
        t0 = time.perf_counter(); arr = []; durs = []
        for d in gen(sp): arr.append(time.perf_counter() - t0); durs.append(d)
        if rep == 0: continue
        r = {"id": s["id"], "audio_s": round(sum(durs), 2), "chunks": len(arr), "first_chunk_s": round(arr[0], 3)}
        for pb in (0.0, 0.3, 1.0): u, stall = simulate(arr, durs, pb); r[f"underruns_pb{pb}"] = u; r[f"stall_s_pb{pb}"] = round(stall, 3)
        print(json.dumps(r), flush=True)
