"""Run a case set and score it.  python3 run.py SET OUT.jsonl (--oracle | --real CATEGORY) [--model M] [--config legacy|cognition]"""
import argparse, json, importlib
from world import World, gate
from score import check

ap = argparse.ArgumentParser()
ap.add_argument("cases"); ap.add_argument("out")
ap.add_argument("--oracle", action="store_true"); ap.add_argument("--real"); ap.add_argument("--model", default="qwen3:14b")
ap.add_argument("--config", default="legacy"); ap.add_argument("--module", default="cases_m6")
ap.add_argument("--only", default="")
a = ap.parse_args()
s = importlib.import_module(a.module).SETS[a.cases]
w = World(f"{a.cases}-{a.config}", site=s["site"], model=a.model, cognition=a.config == "cognition")
gate("POST", "/__mode", {"real": bool(a.real), "category": a.real})
passed = total = 0
with open(a.out, "w") as f:
    readings = importlib.import_module(a.module.replace("cases", "readings")).READINGS[a.cases] if a.oracle and a.config == "cognition" else None
    for i, (conv, said, expect, oracle) in enumerate(s["turns"], 1):
        oracle = readings[i - 1] if readings else oracle
        # A turn with no expectation only builds history: its reading is scripted, so it costs nothing and is not scored.
        setup = expect is None
        if a.real:
            gate("POST", "/__mode", {"real": not setup, "category": a.real})
        if a.oracle or setup:
            gate("POST", "/__script", {"replies": [json.dumps(oracle)] if oracle else []})
        row = w.say(conv, said)
        fails = [] if setup else check(expect, row)
        approval = setup or expect["kind"] in ("approve", "reject")
        total += not approval
        passed += (not approval) and not fails
        f.write(json.dumps({"n": i, "said": said, "expect": expect, "row": row, "fails": fails}) + "\n")
        f.flush()
        print(f"{i:2} {'pass' if not fails else 'FAIL'} {said[:55]!r} {'; '.join(fails)[:110]}")
w.stop()
print(f"passed {passed}/{total} requests")
