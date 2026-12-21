"""Adapter latencies with a real sandboxed browser and no model. Run from anywhere: python3 latency.py OUT.json"""
import json, os, statistics, sys, tempfile, time
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "../../app/browser"))
from client import Adapter

t = {k: [] for k in ("adapter_ready", "open", "navigate", "observe", "click", "back", "cancel_navigation", "close")}
stats = None
def timed(key, f):
    a = time.perf_counter(); r = f(); t[key].append((time.perf_counter() - a) * 1000); return r
for i in range(8):
    with tempfile.TemporaryDirectory() as d:
        a = timed("adapter_ready", lambda: Adapter(d))
        timed("open", lambda: a("open", path="/"))
        for path in ("/projects", "/projects/atlas", "/projects?state=Complete"):
            o = timed("navigate", lambda: a("navigate", path=path))
            timed("observe", lambda: a("observe"))
        o = a("navigate", path="/projects")["result"]
        ref = next(e["ref"] for e in o["elements"] if e["name"] == "Atlas")
        timed("click", lambda: a("click", ref=ref, permit="view"))
        timed("back", lambda: a("back"))
        rid = a.send("navigate", path="/slow"); time.sleep(0.5)
        def cancel():
            a.cancel(rid)
            while a.read().get("id") != rid: pass
        timed("cancel_navigation", cancel)
        stats = a("stats")
        timed("close", lambda: a("close"))
        a.stop()
out = {k: {"n": len(v), "median_ms": round(statistics.median(v), 1), "max_ms": round(max(v), 1)} for k, v in t.items()}
out["memory"] = {k: v for k, v in stats.items() if k not in ("id", "ok")}
json.dump(out, open(sys.argv[1], "w"), indent=1); print(json.dumps(out))
