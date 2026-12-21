"""Warm whisper.cpp latency via whisper-server (model loaded once). Usage: whisper_server_latency.py MODEL MANIFEST"""
import subprocess, sys, time, json, pathlib, urllib.request, uuid, statistics as st, psutil
ROOT = pathlib.Path(__file__).resolve().parents[1]; model, manifest = sys.argv[1], sys.argv[2]; port = 8181
srv = subprocess.Popen([str(ROOT / "build/whisper.cpp/build/bin/whisper-server"), "-m", model, "-t", "8", "--port", str(port), "-l", "en"],
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=ROOT)
t0 = time.time()
while True:
    try: urllib.request.urlopen(f"http://127.0.0.1:{port}/", timeout=1); break
    except Exception:
        if time.time() - t0 > 90: srv.kill(); sys.exit("no start")
        time.sleep(0.3)
p = psutil.Process(srv.pid); load = time.time() - t0
def post(path):
    b = uuid.uuid4().hex; data = open(path, "rb").read()
    body = (f'--{b}\r\nContent-Disposition: form-data; name="file"; filename="a.wav"\r\nContent-Type: audio/wav\r\n\r\n').encode() + data + \
           (f'\r\n--{b}\r\nContent-Disposition: form-data; name="response_format"\r\n\r\njson\r\n--{b}--\r\n').encode()
    t = time.perf_counter(); r = urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/inference", body, {"Content-Type": f"multipart/form-data; boundary={b}"}), timeout=300)
    return json.load(r)["text"].strip(), time.perf_counter() - t
rows = [json.loads(l) for l in open(manifest)]; post(rows[0]["wav"])  # warm-up
lat = []; peak = 0
for r in rows:
    txt, w = post(r["wav"]); lat.append(w / 1.0); peak = max(peak, p.memory_info().rss)
import soundfile as sf
dur = [sf.info(r["wav"]).duration for r in rows]
print(json.dumps(dict(model=pathlib.Path(model).name, load_s=round(load, 2), n=len(lat), final_p50_s=round(st.median(lat), 3),
      final_p95_s=round(sorted(lat)[int(.95 * (len(lat) - 1))], 3), rt_p50=round(st.median(l / d for l, d in zip(lat, dur)), 3), peak_rss_mb=round(peak / 1e6))))
srv.terminate()
