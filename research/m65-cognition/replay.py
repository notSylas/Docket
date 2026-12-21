"""Reconstruct the exact model input behind each recorded failure: replay a recorded run with its own proposals scripted.
Spends no generations."""
import json, sys
from world import World, gate, REPO, SCRATCH

run, site, out = sys.argv[1], sys.argv[2], sys.argv[3]
script = json.load(open(f"{run}.json"))
rows = [json.loads(l) for l in open(f"{run}.jsonl")]
w = World("replay", site=site)
gate("POST", "/__mode", {"real": False})
with open(out, "w") as f:
    for i, ((conv, said), old) in enumerate(zip(script, rows), 1):
        p = dict(old.get("proposal") or {})
        if p.get("action") == "reply":
            p["text"] = old.get("answer") or "Okay."
        open(f"{SCRATCH}/capture.jsonl", "w").close()
        gate("POST", "/__script", {"replies": [json.dumps(p)] if p else []})
        new = w.say(conv, said)
        seen = [json.loads(l) for l in open(f"{SCRATCH}/capture.jsonl")]
        planner = [s["body"] for s in seen if "Conversation state" in json.dumps(s["body"].get("messages"))]
        same = (new.get("status"), new.get("tool")) == (old.get("status"), old.get("tool"))
        f.write(json.dumps({"n": i, "said": said, "recorded": old, "replayed": new, "same_outcome": same,
                            "model_input": planner[0] if planner else None}) + "\n")
        print(i, "=" if same else "DIFFERS", said[:60], "->", new.get("status") or new.get("state"), new.get("tool") or "")
w.stop()
