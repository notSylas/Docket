"""Replay M11's exposed failures against a tree's real service, planner replies scripted from the recorded calls.
This is regression material, not held-out evidence. No model generates anything.
usage: replay.py TREE OUT.json     (TREE is the worktree whose build is exercised)"""
import json, os, pathlib, sys

tree, out = pathlib.Path(sys.argv[1]).resolve(), pathlib.Path(sys.argv[2])
os.environ["MODE"] = "scripted"
os.environ["M11_SCRATCH"] = f"/tmp/claude-1000/renaissance-replay-{tree.name}"
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(tree / "research/m11-ascension"))
import run
from run import m91

calls = {r["n"]: r for r in map(json.loads, open(HERE.parent / "evidence/recorded-model-calls.jsonl"))}
record = json.load(open(tree / "research/m11-ascension/heldout.json"))["files"]
w = run.Product("replay", "contingency", record)
rows = []


def say(case, variant, conv, text, reply=None, scripted=None):
    """reply: number of a recorded call; scripted: a stand-in proposal written for this test (marked as such)."""
    m91.gate("POST", "/__script", {"replies": [calls[reply]["reply"]] if reply else [json.dumps(scripted)] if scripted else []})
    r = w.say(conv, text, "typed")
    row = {"case": case, "variant": variant, "said": text, "reply_source": f"recorded call {reply}" if reply else "written for this test" if scripted else "none",
           "goal": r.get("goal"), "status": r.get("status"), "answer": str(r.get("answer"))[:260]}
    rows.append(row)
    print(f"{case:4} {variant:8} {text!r}\n      [{row['goal']}|{row['status']}] {row['answer'][:170]!r}")


def plan(goal, **more):
    return {"gist": "", "goal": goal, "item": "", "property": "", "replaces": False, "text": "", "value": "", **more}


try:
    # memory: correction (C4-C6) and forgetting (C7-C9)
    say("C", "setup", "c", "keep in mind that Ottoline handles the glaze orders")
    say("C", "setup", "c", "save it")
    say("C4", "exposed", "c3", "Perrin has taken over the glaze orders from Ottoline", 41)
    say("C5", "exposed", "c3", "save it", 42)
    say("C6", "exposed", "c4", "who handles the glaze orders?", 43)
    say("C7", "exposed", "c5", "forget who handles the glaze orders", 44)
    say("C8", "exposed", "c5", "yes, forget it")
    say("C9", "exposed", "c6", "who handles the glaze orders?", 45)
    # reminders (I2-I4)
    say("I2", "exposed", "i", "set a reminder for Friday to water the ferns", 58)
    say("I3", "exposed", "i", "schedule it")
    say("I4", "exposed", "i", "cancel the ferns reminder")
    say("I2", "control", "i2", "remind me on Friday to water the ferns")
    # notices (I6): the recorded reply chose mail; the second row assumes the model now picks the new goal
    say("I6", "exposed", "i6", "anything I should know about?", 59)
    say("I6", "assumed", "i7", "anything I should know about?", scripted=plan("notices"))
    # watches (J0, J1, J5)
    say("J0", "exposed", "j", "keep an eye on Cobalt and tell me if it changes", 60)
    say("J1", "exposed", "j", "schedule it", 61)
    say("J5", "exposed", "j", "do I have any notifications?")
    # returning to something in an application (H3)
    say("H3", "setup", "h", "show me the kiln record in the record viewer")
    say("H3", "exposed", "h", "back to the kiln record: who is looking after it?")
    say("H3", "control", "h", "back to the kiln record")
finally:
    used = m91.gate("GET", "/__state")["used"]
    w.stop()
    out.write_text(json.dumps({"tree": tree.name, "rows": rows, "gate_used_counts": used}, indent=1))
    print("generations counted by the gate:", used)
