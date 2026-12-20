"""Measurements for PERFORMANCE.md. One generation (category audio): an image request abandoned part way, then the model
server's slot is watched until it is free."""
import base64, http.client, json, pathlib, socket, statistics, subprocess, time, glob
from run import gate

def get(path, port=11601):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=10)
    c.request("GET", path)
    return json.loads(c.getresponse().read())

def busy():
    return any(s.get("is_processing") for s in get("/slots"))

def vram():
    return max(int(open(p).read()) for p in glob.glob("/sys/class/drm/card*/device/mem_info_vram_used"))

out = {"vram_bytes": vram(), "meminfo_kb": {l.split(":")[0]: int(l.split()[1]) for l in open("/proc/meminfo") if l.split(":")[0] in ("MemTotal", "MemAvailable", "SwapTotal", "SwapFree")}}
# Latency of every generation this assignment made, split by whether it carried a picture.
rows = [json.loads(l) for l in open("ledger.jsonl")]
done = [r for r in rows if r["event"] == "done" and r.get("timings")]
out["generation_fields"] = sorted(done[-1]["timings"])
def total(r): return (r["timings"].get("prompt_ms", 0) + r["timings"].get("predicted_ms", 0)) / 1000
out["generations"] = {"n": len(done), "median_s": round(statistics.median(map(total, done)), 2), "max_s": round(max(map(total, done)), 2),
    "median_prompt_ms": round(statistics.median(r["timings"]["prompt_ms"] for r in done)), "max_prompt_tokens": max(r.get("prompt_tokens") or 0 for r in done)}
png = base64.b64encode(pathlib.Path("screens/desktop-preview.png").read_bytes()).decode()
body = json.dumps({"model": "qwen4", "stream": False, "messages": [{"role": "user", "content": "Describe every part of this picture at length.", "images": [png]}], "options": {"num_predict": 600, "temperature": 0}})
gate("POST", "/__mode", {"real": True, "category": "audio", "backend": "llamacpp", "upstream_model": "qwen4", "reasoning": "off"})
s = socket.create_connection(("127.0.0.1", 11596))
s.sendall(f"POST /api/chat HTTP/1.1\r\nHost: x\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\nConnection: close\r\n\r\n{body}".encode())
start = time.time()
while not busy() and time.time() - start < 10:
    time.sleep(0.02)
time.sleep(1.5)
was = busy()
s.close()
t = time.time()
while busy() and time.time() - t < 30:
    time.sleep(0.02)
out["cancel_image_generation"] = {"was_processing": was, "slot_free_after_s": round(time.time() - t, 3), "still_processing": busy()}
out["vram_bytes_after"] = vram()
gate("POST", "/__mode", {"real": False, "category": None})
out["used"] = gate("GET", "/__state")["used"]
pathlib.Path("perf.json").write_text(json.dumps(out, indent=1))
print(json.dumps(out))
