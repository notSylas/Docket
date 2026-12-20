"""Product journeys A-F through the integrated daemon with Qwen4 (category development). Desktop clicks are stood in
for by the same approval API the desktop uses."""
import json, pathlib, time
from run import World, gate

out = {}
files = {
    "reports/Harbour-Lantern-Survey.md": "# Harbour Lantern Survey\n\nAlso known as: Lantern.\nStatus: Open\nBudget: 7,200\n",
    "data/lantern-costs.md": "Project: Lantern\nBudget: 8,100\n",
    "reports/Cobalt-Footbridge.md": "# Cobalt Footbridge\n\nStatus: Planning\nLead: Dara Quill\n",
}
docs = {"depot-fees.csv": "Item,Amount (USD)\nRent,1200\nPower,340\nCleaning,160\n"}
w = World("journeys", "development", files=files, documents=docs)


def say(j, conv, said):
    r = w.say(conv, said)
    r.pop("proposal", None)
    out.setdefault(j, []).append(r)
    print(j, json.dumps({k: r.get(k) for k in ("said", "goal", "status", "answer", "calls", "s")})[:330], flush=True)
    return r


def pending(tool):
    return next((a for a in reversed(w.actions()) if a["state"] == "awaiting_approval" and a["tool"] == tool), None) or next(
        (a for a in w.actions() if a["state"] == "awaiting_approval"), None)


def check(j, name, ok):
    out.setdefault(j + "_checks", {})[name] = bool(ok)
    print(j, "CHECK", name, bool(ok), flush=True)


try:
    say("A", "a", "What is a tide table used for?")
    say("A", "a", "Shorter, please.")
    r = say("B", "b", "What do the depot fees add up to in my documents?")
    check("B", "total 1700", "1,700" in r["answer"] or "1700" in r["answer"])
    say("C", "c", "Put together a report on the Harbour Lantern Survey from my files.")
    say("C", "c", "Meanwhile, what is a heron?")
    say("C", "c", "How is that report coming along?")
    t = w.until(1)
    say("C", "c", "Is it ready now?")
    a = pending("workspace.create")
    check("E", "preview has both budgets", a and "7,200" in json.dumps(a) and "8,100" in json.dumps(a))
    check("E", "nothing written before approval", w.disk("reports/Harbour-Lantern-Survey-summary.md") is None)
    if a:
        w.decide(a["id"])
        t = w.until(1, ("completed", "failed"))
    written = sorted(str(p.relative_to(w.data / "workspace")) for p in (w.data / "workspace").rglob("*summary*.md"))
    check("E", "file written and task completed", t["state"] == "completed" and written)
    before = len(w.sent())
    say("D", "d", "Tell Priya that the fix goes out on Thursday.")
    say("D", "d", "What files are in my workspace?")
    say("D", "d", "The Harbour Foods one.")
    a = pending("mail.send")
    check("D", "preview to the chosen person", a and "priya.shah@harbourfoods.example" in json.dumps(a) and len(w.sent()) == before)
    if a:
        w.decide(a["id"])
        time.sleep(1)
    check("D", "mailbox has one new message to her", len(w.sent()) == before + 1 and w.sent()[-1]["to"] == "priya.shah@harbourfoods.example")
    say("F", "f", "Prepare a report on Cobalt Footbridge from my files.")
    say("F", "f", "Also write up a report on Atlas from my files.")
    say("F", "f", "Which tasks are still going?")
    say("F", "f", "Drop number two.")
    states = {t["number"]: t["state"] for t in w.tasks()["tasks"]}
    out["F_states"] = states
    check("F", "only task 2 cancelled", states.get(2) == "cancelled" and states.get(3) not in ("cancelled", None))
    out["used"] = gate("GET", "/__state")["used"]
    print(states, out["used"])
finally:
    pathlib.Path("journeys.json").write_text(json.dumps(out, indent=1))
    w.stop()
