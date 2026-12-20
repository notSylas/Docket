"""Benchmark the official Pocket TTS Rust binary. Usage: tts_rust.py VARIANT VOICE [--repeats N] [--quantize] [--out DIR]
Cold: `generate` CLI wall time (fresh process, model files in page cache) = cold-start-to-WAV.
Warm: `serve` process, POST /tts, time-to-first-byte (TTFB: includes the 44-byte WAV header, so it is an upper
bound for first audio sample, first PCM data arrives in same or next chunk), RTF, server RSS peak, server CPU.
Abort test: client closes socket after 3 chunks; next request's TTFB shows how fast the server is free again."""
import argparse, glob, http.client, json, os, pathlib, re, subprocess, sys, time, urllib.parse, psutil, wave, io
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools")); from speech_norm import normalize, verify
ap = argparse.ArgumentParser(); ap.add_argument("variant"); ap.add_argument("voice"); ap.add_argument("--repeats", type=int, default=5)
ap.add_argument("--quantize", action="store_true"); ap.add_argument("--out", default=None); ap.add_argument("--port", type=int, default=8123)
a = ap.parse_args()
BIN = glob.glob(str(ROOT / "bin/pocket-rust/*/pocket-tts"))[0]
env = dict(os.environ, HF_HUB_OFFLINE="1", HF_HOME=str(ROOT / "models/hf"))
scripts = json.load(open(ROOT / "bench/tts_scripts.json"))
def emit(**k): print(json.dumps(k), flush=True)
prepared = []
for s in scripts:
    sp, led = normalize(s["text"]); iss = verify(s["text"], sp, led)
    if iss: emit(event="skipped_unverified", id=s["id"], issues=iss)
    else: prepared.append((s, sp))
q = ["--quantize"] if a.quantize else []
# The official v4.0.1 Rust asset pins a repo revision that lacks english_2026-10 voice embeddings, so for that model we pass the
# Python package's config (newer pinned revision) and a local cached voice file. Other variants use --language directly.
if a.variant == "english_2026-10":
    CFG = glob.glob(str(ROOT / ".venv-pocket/lib/python*/site-packages/pocket_tts/config/english_2026-10.yaml"))[0]
    VOICE = glob.glob(str(ROOT / f"models/hf/hub/models--kyutai--pocket-tts-without-voice-cloning/snapshots/a7056f5*/languages/english_2026-10/embeddings/{a.voice}.safetensors"))[0]
    MODEL_ARGS, VOICE_ARG, POST_VOICE = ["--config", CFG], VOICE, None
else:
    MODEL_ARGS, VOICE_ARG, POST_VOICE = ["--language", a.variant], a.voice, a.voice
# ---- cold CLI
for s, sp in prepared[:4]:
    t = time.perf_counter()
    r = subprocess.run([BIN, "generate"] + MODEL_ARGS + ["--voice", VOICE_ARG, "--text", sp, "--output-path", "/dev/null.wav" if False else f"/tmp/claude-1000/s/325070195211/scratchpad/rust_cold.wav"] + q,
                       capture_output=True, text=True, env=env)
    wall = time.perf_counter() - t
    m = re.search(r"Generated: (\d+) ms of audio in (\d+) ms", r.stderr + r.stdout)
    emit(event="cold_cli", id=s["id"], wall_s=round(wall, 3), audio_ms=int(m[1]) if m else None, gen_ms=int(m[2]) if m else None, rc=r.returncode)
# ---- warm server
srv = subprocess.Popen([BIN, "serve"] + MODEL_ARGS + ["--default-voice", VOICE_ARG, "--port", str(a.port)] + q, env=env,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
p = psutil.Process(srv.pid); t0 = time.perf_counter()
while True:
    try:
        c = http.client.HTTPConnection("localhost", a.port, timeout=5); c.request("GET", "/"); c.getresponse().read(); break
    except Exception:
        if time.perf_counter() - t0 > 60: sys.exit("server did not start")
        time.sleep(0.05)
emit(event="server_ready", startup_s=round(time.perf_counter() - t0, 3), rss_mb=round(p.memory_info().rss / 1e6, 1))
def post(text, abort_after=None):
    c = http.client.HTTPConnection("localhost", a.port, timeout=120)
    body = urllib.parse.urlencode({"text": text} if POST_VOICE is None else {"text": text, "voice_url": POST_VOICE})
    t = time.perf_counter(); c.request("POST", "/tts", body, {"Content-Type": "application/x-www-form-urlencoded"})
    r = c.getresponse(); first = None; data = b""; n = 0
    while True:
        ch = r.read1(65536)
        if not ch: break
        data += ch; n += 1
        if first is None and len(data) > 44 + 480: first = time.perf_counter() - t   # first 10 ms of real PCM, not the WAV header
        if abort_after and n >= abort_after: c.close(); return first, time.perf_counter() - t, data
    return first if first is not None else time.perf_counter() - t, time.perf_counter() - t, data
peak = p.memory_info().rss
for rep in range(a.repeats + 1):
    for s, sp in prepared:
        c0 = p.cpu_times(); first, wall, data = post(sp); c1 = p.cpu_times()
        pcm = max(len(data) - 44, 0); dur = pcm / 2 / 24000   # 16-bit mono 24 kHz
        peak = max(peak, p.memory_info().rss)
        emit(event="utt", id=s["id"], cat=s["cat"], rep=rep, warm=rep > 0, first_audio_s=round(first, 4), wall_s=round(wall, 4),
             audio_s=round(dur, 3), rtf=round(wall / dur, 4) if dur else None, cpu_s=round((c1.user + c1.system) - (c0.user + c0.system), 3),
             rss_mb=round(p.memory_info().rss / 1e6, 1))
        if a.out and rep == 1:
            pathlib.Path(a.out).mkdir(parents=True, exist_ok=True)
            open(pathlib.Path(a.out) / f"{s['id']}.wav", "wb").write(data)
    long = [sp for s, sp in prepared if s["id"] == "long1"]
    if rep >= 1 and long:
        f, w, _ = post(long[0], abort_after=3); t = time.perf_counter(); f2, w2, _ = post(prepared[0][1])
        emit(event="abort_then_next", rep=rep, next_first_audio_s=round(f2, 4))
emit(event="summary", server_peak_rss_mb=round(peak / 1e6, 1))
srv.terminate(); srv.wait(10)
