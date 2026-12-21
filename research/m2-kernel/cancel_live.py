"""Cancel a real document question while the model is generating, then time what follows. Costs 3 generations.
  python cancel_live.py SOCKET GENLOG OUT.json"""
import glob, json, sys, threading, time
from replay import call, U

sock, genlog, out = sys.argv[1:4]
count = lambda: sum(1 for _ in open(genlog))
busy_file = sorted(glob.glob("/sys/class/drm/card*/device/gpu_busy_percent"))
busy = lambda: max(int(open(p).read()) for p in busy_file) if busy_file else None
conv = call(sock, "POST", "/v1/kernel/conversations")["current"]
events, t0 = [], time.time()


def long_turn():
    c = U(sock)
    body = {"conversation_id": conv, "stream": True, "utterance": "Explain every obligation in the harbour ferry charter in detail, one by one."}
    c.request("POST", "/v1/kernel/turns", json.dumps(body), {"Content-Type": "application/json"})
    for line in c.getresponse():
        if line.startswith((b"event:", b"data:")):
            events.append((round(time.time() - t0, 3), line.decode().strip()[:400]))


before = count()
th = threading.Thread(target=long_turn, daemon=True)
th.start()
while count() < before + 2 and time.time() - t0 < 60:
    time.sleep(0.02)
if count() < before + 2:
    sys.exit(f"the worker never started generating; events: {events}")
time.sleep(0.7)
result = {"generating_after_s": round(time.time() - t0 - 0.7, 3), "gpu_busy_before_cancel": busy()}
t1 = time.time()
stopped = call(sock, "POST", "/v1/kernel/turns", {"conversation_id": conv, "utterance": "stop"})
result["stop_reply_ms"] = round((time.time() - t1) * 1000)
result["stop_answer"] = stopped["turn"].get("answer")
samples, ready = [], None
while time.time() - t1 < 4:
    state = call(sock, "GET", "/v1/status")["worker"]["state"]
    samples.append((round(time.time() - t1, 2), busy(), state))
    if state == "up" and ready is None and any(s[2] != "up" for s in samples):
        ready = samples[-1][0]
    time.sleep(0.1)
result["worker_states"] = sorted({s[2] for s in samples})
result["worker_up_again_after_s"] = ready
result["gpu_busy_after_cancel"] = [(s[0], s[1]) for s in samples[::3]]
t2 = time.time()
nxt = call(sock, "POST", "/v1/kernel/turns", {"conversation_id": conv, "utterance": "In one sentence, what causes tides?"})
result["next_request_ms"] = round((time.time() - t2) * 1000)
result["next_answer"] = nxt["turn"].get("answer")
th.join(5)
turns = call(sock, "GET", f"/v1/kernel/conversations/{conv}")
first = turns["turns"][0]
result["cancelled_turn"] = {"status": first.get("status"), "action": {k: (first.get("action") or {}).get(k) for k in ("tool", "status", "cancellation")}, "answer": first.get("answer")}
result["generations_used"] = count() - before
result["events"] = events
json.dump(result, open(out, "w"), indent=1)
print(json.dumps({k: v for k, v in result.items() if k != "events"}, indent=1))
