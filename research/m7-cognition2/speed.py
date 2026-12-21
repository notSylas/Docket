"""Qwen4 speed, context, speculative decoding and cancellation smoke (llama.cpp). Every generation goes through the gate,
except the cancelled one, which is written to the ledger here before it is sent. Writes speed.json."""
import http.client, json, os, pathlib, subprocess, time, glob

H = pathlib.Path(__file__).parent
M = pathlib.Path.home() / "docket-m7-models"
resolver = json.loads(open(H / "eval/inputs.jsonl").readline())["body"]
filler = " ".join(f"Record {i}: the {['oven','mixer','van','till'][i%4]} on route {i%17} was checked and logged at {6+i%12}:{i%60:02d}." for i in range(260))
long_body = {"model": "qwen4", "stream": False, "messages": [{"role": "user", "content": filler + "\n\nIn about 300 words, describe what these records are for and how a small bakery could use them."}],
             "options": {"num_predict": 400, "temperature": 0, "seed": 7}}
card = max(glob.glob("/sys/class/drm/card?/device/mem_info_vram_total"), key=lambda p: int(open(p).read())).replace("total", "used")
vram = lambda: round(int(open(card).read()) / 1e9, 2)
out = {}


def post(port, path, body):
    c = http.client.HTTPConnection("127.0.0.1", port, timeout=600)
    c.request("POST", path, json.dumps(body), {"Content-Type": "application/json"})
    r = c.getresponse()
    return r.status, json.loads(r.read())


def gen(name, body):
    post(11599, "/__mode", {"real": True, "category": "smoke", "backend": "llamacpp", "upstream_model": "qwen4", "reasoning": "off"})
    t = time.time()
    status, v = post(11599, "/api/chat", body)
    t = time.time() - t
    tm = v.get("timings") or {}
    out[name] = {"status": status, "seconds": round(t, 2), "vram_gb": vram(), **{k: round(tm[k], 1) for k in ("prompt_n", "prompt_ms", "prompt_per_second", "predicted_n", "predicted_ms", "predicted_per_second", "draft_n", "draft_n_accepted") if k in tm}}
    print(name, out[name], flush=True)


def server(*args):
    subprocess.run([H / "llama.sh", "stop"], check=True)
    if not args:
        return
    t = time.time()
    subprocess.run([H / "llama.sh", "start", *args], check=True, timeout=600)
    return round(time.time() - t, 2)


def sectors():
    return next(int(l.split()[5]) for l in open("/proc/diskstats") if l.split()[2] == "nvme1n1")


server()
for f in M.glob("Qwen4*.gguf"):   # forget these two files' cached pages (needs no privilege)
    fd = os.open(f, os.O_RDONLY); os.posix_fadvise(fd, 0, 0, os.POSIX_FADV_DONTNEED); os.close(fd)
s, t = sectors(), None
t = server("8192")
out["cold_load"] = {"seconds": t, "ssd_read_gb": round((sectors() - s) * 512 / 1e9, 2), "vram_gb": vram()}
print(out["cold_load"])
gen("mtp_off_long", long_body)
server()
out["warm_load_s"] = server("8192", "--spec-type", "draft-mtp", "--spec-draft-n-max", "3")
gen("mtp_on_long", long_body)
gen("mtp_on_resolver", resolver)
for ctx in ("2048", "4096"):
    server(ctx)
    gen(f"ctx{ctx}_resolver", resolver)
server("8192")
# Cancellation: close the stream after ten tokens and see how long the slot stays busy.
with open(H / "ledger.jsonl", "a") as f:
    f.write(json.dumps({"event": "attempt", "n": "cancel-probe", "category": "smoke", "backend": "llamacpp", "model": "qwen4", "reasoning": "off", "t": time.time()}) + "\n")
c = http.client.HTTPConnection("127.0.0.1", 11601, timeout=60)
c.request("POST", "/v1/chat/completions", json.dumps({"messages": long_body["messages"], "stream": True, "max_tokens": 400, "chat_template_kwargs": {"enable_thinking": False}}), {"Content-Type": "application/json"})
r, n = c.getresponse(), 0
while n < 10:
    if r.readline().startswith(b"data:"):
        n += 1
t = time.time()
r.close(); c.close()
while True:
    q = http.client.HTTPConnection("127.0.0.1", 11601, timeout=10)
    q.request("GET", "/slots")
    slots = json.loads(q.getresponse().read())
    if not any(x.get("is_processing") for x in slots) or time.time() - t > 30:
        break
    time.sleep(0.005)
out["cancel"] = {"slot_idle_after_ms": round((time.time() - t) * 1000)}
print(out["cancel"])
server()
(H / "speed.json").write_text(json.dumps(out, indent=1))
