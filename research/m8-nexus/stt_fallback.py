"""The CPU fallback recogniser (whisper.cpp small.en) against Parakeet on the same clips.
  python3 -I stt_fallback.py REPO FILES_WAV   -> research/m8-nexus/stt-fallback.json"""
import glob, json, pathlib, re, subprocess, sys, time, urllib.request

repo, wav = map(pathlib.Path, sys.argv[1:]); V = repo / "voice-rd"


def post(port, path):
    B = "----probe"
    body = b"".join(f'--{B}\r\nContent-Disposition: form-data; name="{k}"\r\n\r\n{v}\r\n'.encode() for k, v in [("response_format", "json"), ("language", "en"), ("temperature", "0.0")])
    body += f'--{B}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n'.encode() + pathlib.Path(path).read_bytes() + f"\r\n--{B}--\r\n".encode()
    req = urllib.request.Request(f"http://127.0.0.1:{port}/inference", body, {"Content-Type": f"multipart/form-data; boundary={B}"})
    return json.load(urllib.request.urlopen(req, timeout=60))["text"].strip()


norm = lambda t: re.sub(r"[^a-z0-9' ]", " ", t.lower()).split()


def errors(ref, hyp):
    a, b = norm(ref), norm(hyp); d = list(range(len(b) + 1))
    for i, x in enumerate(a, 1):
        prev, d[0] = d[0], i
        for j, y in enumerate(b, 1):
            prev, d[j] = d[j], min(d[j] + 1, d[j - 1] + 1, prev + (x != y))
    return d[-1], len(a)


prompts = dict(re.findall(r'\( (\w+) "(.*)" \)', (V / "data/arctic-indian/cmuarctic.data").read_text()))
clips = []
for d in ["ksp", "x_gka", "x_slp", "x_aup", "x_axb"]:
    found = sorted(glob.glob(str(V / f"data/arctic-indian/{d}/**/*.wav"), recursive=True))
    clips += [(p, prompts[pathlib.Path(p).stem]) for p in found[:16] if pathlib.Path(p).stem in prompts]
engines = {"whisper small.en (CPU)": [str(V / "build/whisper.cpp/build/bin/whisper-server"), "-m", str(V / "models/whisper/ggml-small.en.bin"), "-t", "16", "--host", "127.0.0.1", "--port", "11671"],
           "parakeet v2 int8 (CPU)": [str(V / ".venv/bin/python"), "-I", str(V / "tools/parakeet_server.py"), "--port", "11672"]}
out = {}
for name, cmd in engines.items():
    port = int(cmd[-1]); text = None; p = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        for _ in range(300):
            try:
                text = post(port, wav); break
            except OSError:
                time.sleep(0.2)
        e = n = 0; t = time.time()
        for clip, ref in clips:
            a, b = errors(ref, post(port, clip)); e += a; n += b
        out[name] = {"synthetic_request": text, "clips": len(clips), "wer": round(e / n, 4), "errors": e, "words": n, "mean_ms": round(1000 * (time.time() - t) / len(clips))}
        print(name, out[name], flush=True)
    finally:
        p.terminate(); p.wait()
(repo / "research/m8-nexus/stt-fallback.json").write_text(json.dumps(out, indent=1))
