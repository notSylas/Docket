"""Real Qwen4: three requests at once, and how long the model stays busy after a response is cancelled ("contingency")."""
import http.client, json, threading, time
from run import HERE, World, gate

w = World("release", "contingency")
res = {}


def busy():
    c = http.client.HTTPConnection("127.0.0.1", 11601, timeout=10)
    c.request("GET", "/slots")
    return sum(s.get("is_processing", False) for s in json.loads(c.getresponse().read()))


try:
    took = {}
    def one(n):
        t0 = time.time()
        r = w.say(f"q{n}", ["Name a colour.", "Name a fruit.", "Name a river."][n])
        took[n] = (round(time.time() - t0, 2), r["status"])
    ts = [threading.Thread(target=one, args=(n,)) for n in range(3)]
    [t.start() for t in ts]; [t.join() for t in ts]
    res["three_at_once"] = {"s_status": sorted(took.values()), "gate": w.tasks()["resources"]["generation_gate"]}
    out = {}
    t = threading.Thread(target=lambda: out.update(w.say("long", "Explain in as much detail as you can how a sailing boat moves against the wind.")))
    t.start()
    seen = []
    end = time.time() + 30
    while time.time() < end and not busy():
        time.sleep(0.02)
    time.sleep(1.0)
    t0 = time.time()
    stop = w.say("long", "stop")
    t.join(30)
    res["cancel"] = {"stop_answer": stop["answer"][:80], "stop_s": stop["s"], "turn_returned_after_s": round(time.time() - t0, 3), "turn_status": out.get("status")}
    while busy() and time.time() - t0 < 90:
        time.sleep(0.05)
    res["cancel"]["model_idle_after_s"] = round(time.time() - t0, 2)
    res["cancel"]["gate_after"] = w.tasks()["resources"]["generation_gate"]
finally:
    res["generations"] = gate("GET", "/__state")["used"]
    (HERE / "release.json").write_text(json.dumps(res, indent=1))
    print(json.dumps(res, indent=1))
    w.stop()
