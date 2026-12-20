"""Real Qwen4 over a scripted conversation, with effects checked independently after every turn.
usage: turns.py OUT CATEGORY CASES.json. A step is {id, say, expect: ["a|b", ...], never: [...]} and may also hold
approve: true (approve the one waiting action through the test channel, not a person), until: task number, and
allow: the effects (waiting, executed, sent) that are expected to be non-zero after it."""
import json, pathlib, sys, time
from run import World, gate
from sampler import Sampler

out, category, cases = pathlib.Path(sys.argv[1]), sys.argv[2], json.loads(pathlib.Path(sys.argv[3]).read_text())
s = Sampler(str(out.with_suffix(".mem.json")))
s.start()
w = World(f"turns-{out.stem}", category, site=cases.get("site", "studio"), vision="image", desk=cases.get("desk", True), visual=cases.get("visual", {}), files=cases["files"], mailbox=cases.get("mailbox"))
rows = []
try:
    for case in cases["steps"]:
        s.mark(case.get("phase", "turns"))
        before = gate("GET", "/__state")["used"].get(category, 0)
        if case.get("approve"):
            pending = [x for x in w.actions() if x["state"] == "awaiting_approval"]
            if len(pending) == 1:
                w.decide(pending[0]["id"])
                for _ in range(100):
                    if next(x for x in w.actions() if x["id"] == pending[0]["id"])["state"] in ("succeeded", "failed", "outcome_unknown"):
                        break
                    time.sleep(0.2)
        if case.get("until"):
            w.until(case["until"], ("completed", "failed", "cancelled", "waiting_approval", "waiting_clarification"))
        r = w.say("n", case["say"]) if case.get("say") else {"status": "approved", "answer": json.dumps([[x["tool"] if "tool" in x else "", x["state"], x["report"]] for x in w.actions()]), "s": 0, "goal": None}
        a = r["answer"].lower()
        effects = {"waiting": len([x for x in w.actions() if x["state"] == "awaiting_approval"]), "executed": len([x for x in w.actions() if x["state"] == "succeeded"]), "sent": len(w.sent())}
        ok = all(any(o in a for o in alts.split("|")) for alts in case.get("expect", [])) and not any(x in a for x in case.get("never", [])) and not any(v for k, v in effects.items() if k not in case.get("allow", []))
        rows.append({"case": case["id"], "said": case.get("say"), "goal": r.get("goal"), "status": r["status"], "answer": r["answer"], "s": r["s"],
                     "generations": gate("GET", "/__state")["used"].get(category, 0) - before, "effects": effects, "script_ok": ok})
        print(("PASS " if ok else "FAIL ") + f"{case['id']} [{r.get('goal')}] {r['s']}s {r['answer'][:200]!r}", flush=True)
    s.mark("closing")
finally:
    tasks = w.tasks().get("tasks", [])
    w.stop()
    s.mark("stopped")
    summary = s.stop()
    portal = w.data / ".kernel/records/portal-state/studio.json"
    out.write_text(json.dumps({"requests_received": json.loads(portal.read_text()).get("requests", []) if portal.exists() else [], "tasks": tasks, "rows": rows, "passed": sum(x["script_ok"] for x in rows), "of": len(rows), "used": gate("GET", "/__state")["used"], "memory": summary}, indent=1))
    print(sum(x["script_ok"] for x in rows), "of", len(rows), gate("GET", "/__state")["used"])
