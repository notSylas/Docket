"""Exposed development probes (category diagnostics). Not evaluation cases."""
import json, pathlib, sys, time
from run import World, gate

w = World("diag", "diagnostics")
out = []
REAL = {"real": True, "category": "diagnostics", "backend": "llamacpp", "upstream_model": "qwen4", "reasoning": "off"}


def probe(conv, said):
    r = w.say(conv, said)
    r.pop("proposal", None)
    out.append(r)
    print(json.dumps({k: r.get(k) for k in ("said", "goal", "status", "answer", "calls", "s")})[:420], flush=True)
    return r


def report(item, n):
    w.mode({"real": False, "category": None})
    w.http("POST", "/v1/kernel/work", {"template": "workspace_report", "params": {"item": item}, "goal": f"report on {item}", "request_id": f"d{n}"})
    t = w.until(n)
    w.mode(REAL)
    return t


report("Atlas", 1)
report("Ember", 2)
probe("a", "Any joy with that write-up yet?")
probe("b", "Is anything held up because of me?")
probe("c", "I don't want number two after all.")
probe("d", "Bin the Atlas summary you were putting together.")
probe("e", "How are you doing today?")
probe("f", "Let Priya Shah know the export fix ships on Friday.")
probe("g", "Drop Priya Menon a line to say I'm on it.")
probe("h", "Has that message actually gone?")
probe("h", "What did Priya Shah pass along?")
print(json.dumps({t["number"]: t["state"] for t in w.tasks()["tasks"]}))
print(json.dumps(gate("GET", "/__state")["used"]))
pathlib.Path(__file__).with_name("diag.json").write_text(json.dumps(out, indent=1))
w.stop()
