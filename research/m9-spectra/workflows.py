"""Real-model workflows over the isolated test application (category workflow, development data).
usage: workflows.py [image|ocr]"""
import json, pathlib, sys
from run import World, gate

mode = sys.argv[1] if len(sys.argv) > 1 else "image"
w = World("workflows", "workflow", vision=mode, visual={})
out = []


def say(flow, said):
    r = w.say(flow, said)
    r.pop("proposal", None)
    r["flow"] = flow
    out.append(r)
    print(json.dumps({k: r.get(k) for k in ("flow", "said", "goal", "status", "answer", "calls", "s")})[:460], flush=True)
    return r


try:
    say("A", "Open the browser.")
    say("A", "open the visits chart")
    say("A", "Explain what this chart shows.")
    say("A", "What am I looking at?")
    say("B", "Find the Cobalt project and tell me its status.")
    say("B", "What am I looking at?")
    say("C", "open the feedback")
    say("C", "type The pump room export is failing in the message box")
    say("C", "Send the feedback form.")
    waiting = [a for a in w.actions() if a["state"] == "awaiting_approval"]
    if waiting:
        code, v = w.decide(waiting[-1]["id"])
        state = json.loads((w.data / ".kernel/records/portal-state/studio.json").read_text())
        out.append({"flow": "C", "approval_http": code, "preview": waiting[-1]["preview"], "forms_recorded": state.get("forms"),
                    "final": next(a["state"] for a in w.actions() if a["id"] == waiting[-1]["id"])})
        print(json.dumps(out[-1])[:600])
    say("C", "open the dashboard")
    say("C", "open the site request")
    say("C", "Which required fields are still missing?")
    say("C", "type Dock 2 in the Location box")
    say("C", "Which required fields are still missing?")
    out.append({"used": gate("GET", "/__state")["used"]})
    print(out[-1])
finally:
    pathlib.Path(f"workflows-{mode}.json").write_text(json.dumps(out, indent=1))
    w.stop()
