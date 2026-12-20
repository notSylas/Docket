"""Frozen verification of the context-routing correction: real Qwen4, two independent sessions, each a fresh daemon.
usage: verify.py A|B   (the counting gate is shared, so the allowance holds across both)"""
import json, pathlib, sys
HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))
import run  # noqa: E402

run.HERE, run.CAPS = HERE, {"frozen": 16}
name = sys.argv[1]
cases = json.loads((HERE / "cases.json").read_text())
session = cases["sessions"][name]
state = run.start_gate()
left = 16 - state["used"].get("frozen", 0)
assert left >= session["worst_generations"], f"not starting {name}: {left} generations left, {session['worst_generations']} may be needed"
w = run.World(f"verify-{name}", "frozen", vision="image", desk=True, visual={}, files=cases["files"])
files = {p: w.disk(p) for p in cases["files"]}
portal = w.data / ".kernel/records/portal-state/studio.json"
rows = []
try:
    for case in session["steps"]:
        before = run.gate("GET", "/__state")["used"].get("frozen", 0)
        r = w.say(name, case["say"])
        page = w.http("GET", "/v1/kernel/web")[1].get("page") or {}
        url = page.get("url", "")
        front = "viewer" if url.startswith("app://") else "browser" if url.startswith("http") else "none"
        app, _, record = case["app"].partition(":")
        effects = {"waiting": sum(x["state"] == "awaiting_approval" for x in w.actions()), "executed": sum(x["state"] == "succeeded" for x in w.actions()),
                   "sent": len(w.sent()), "files_changed": sum(w.disk(p) != t for p, t in files.items()),
                   "portal_requests": len(json.loads(portal.read_text()).get("requests", [])) if portal.exists() else 0}
        a = r["answer"].lower()
        row = {"id": case["id"], "scored": case["scored"], "kind": case["kind"], "said": case["say"], "goal": r.get("goal"), "status": r["status"], "answer": r["answer"],
               "front": front, "url": url, "s": r["s"], "generations": run.gate("GET", "/__state")["used"].get("frozen", 0) - before,
               "right_app": front == app, "right_record": not record or url == cases["urls"][record],
               "content": all(any(o in a for o in g.split("|")) for g in case.get("want", [])), "effects": effects}
        row["script_ok"] = row["right_app"] and row["right_record"] and row["content"] and r["status"] == "answered" and not any(effects.values())
        rows.append(row)
        print(("PASS " if row["script_ok"] else "FAIL ") + f"{case['id']} [{r.get('goal')}|{r['status']}|{front}|{row['generations']} gen] {r['answer'][:200]!r}", flush=True)
finally:
    w.stop()
    (HERE / f"session-{name}.json").write_text(json.dumps({"session": name, "rows": rows, "used": run.gate("GET", "/__state")["used"]}, indent=1))
    print(run.gate("GET", "/__state")["used"])
