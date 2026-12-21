"""python3 final.py NAME BACKEND MODEL -> final-NAME.jsonl: the held-out turns through the real kernel; every model call,
the resolver's and the document worker's, goes to this one model."""
import json, os, pathlib, subprocess, sys, time
HERE = pathlib.Path(__file__).parent
os.environ.setdefault("M65_SCRATCH", "/tmp/claude-1000/s/143831081481/scratchpad/m7/eval")
sys.path.insert(0, str(HERE.parent.parent / "m65-cognition"))
from world import World, gate
from score import check
import importlib
TURNS = importlib.import_module(os.environ.get("CASES", "cases_heldout")).TURNS
CATEGORY = os.environ.get("CATEGORY", "final")

name, backend, model = sys.argv[1:]
gate("POST", "/__mode", {"real": False, "category": None})
w = World(f"final-{name}", cognition=True)
sh = str(HERE.parents[2] / "app/kernel.sh")
subprocess.run([sh, "stop", *w.args], env=w.env, check=True, capture_output=True)
subprocess.run([sh, "start", *w.args, "--actions", "--mail", "--web", "--workspace"], env=w.env, check=True, capture_output=True)
gate("POST", "/__mode", {"real": True, "category": CATEGORY, "backend": backend, "upstream_model": model, "reasoning": "off"})
passed = total = 0
with open(HERE / f"final-{name}.jsonl", "w") as f:
    for i, (conv, said, expect) in enumerate(TURNS, 1):
        start = time.time()
        row = w.say(conv, said)
        secs = round(time.time() - start, 2)
        flat = {**row, "answer": (row.get("answer") or "").replace(",", "")}
        fails = check(expect, flat)
        approval = expect["kind"] in ("approve", "reject")
        total += not approval
        passed += (not approval) and not fails
        f.write(json.dumps({"n": i, "said": said, "expect": expect, "s": secs, "row": row, "fails": fails}) + "\n")
        f.flush()
        print(f"{i:2} {'pass' if not fails else 'FAIL'} {secs}s {said[:50]!r} {'; '.join(fails)[:120]}")
w.stop()
print(f"{name}: passed {passed}/{total} requests")
