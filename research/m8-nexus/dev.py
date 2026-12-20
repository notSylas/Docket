"""Workflow development with real Qwen4 (the "development" allowance). Uses the sample fixtures plus one mail thread.
  python3 dev.py NAME CASE [CASE ...]   -> dev-NAME.jsonl; cases: check chat followup update report questions"""
import json, sys, time
from run import HERE, World, gate

name, wanted = sys.argv[1], sys.argv[2:]
w = World(f"dev-{name}", os.environ.get("CATEGORY", "development") if (os := __import__("os")) else "", mailbox=HERE / "dev-mailbox.json")
out = open(HERE / f"dev-{name}.jsonl", "w")


def log(kind, row):
    out.write(json.dumps({"case": kind, **row}) + "\n")
    out.flush()
    if "said" in row:
        print(f"[{kind}] {row['said'][:60]!r} -> {row['status']} goal={row['goal']} {row['s']}s\n      {row['answer'][:400]!r}".replace("\\n", " | "))
    else:
        print(f"[{kind}] task {row['number']} {row['state']} gens={row['generations']} {row['active_ms']}ms error={row['error']!r}")
        for s in row["steps"]:
            print(f"      {s['state']:8} {s['title']}: {s['note'][:200]}")


def say(kind, conv, said):
    r = w.say(conv, said)
    log(kind, r)
    return r


def last():
    return max((t["number"] for t in w.tasks()["tasks"]), default=0)


try:
    for case in wanted:
        if case == "check":
            say(case, "c1", "Can you check whether everything agrees about Atlas?")
            say(case, "c1", "While that runs, what is a heron?")
            say(case, "c1", "How far have you got?")
            t = w.until(last())
            log(case, t)
            if t["action"]:
                print([a for a in w.actions() if a["id"] == t["action"]["id"]][0]["preview"] if "preview" in w.actions()[-1] else json.dumps(w.actions()[-1])[:1500])
                w.decide(t["action"]["id"])
                log(case, w.until(t["number"], ("completed", "failed")))
                print(w.disk("reports/Atlas-discrepancy-check.md"))
        elif case == "followup":
            say(case, "c2", "Work through what Priya needs and get a reply ready for me.")
            t = w.until(last())
            log(case, t)
            say(case, "c2", "The Harbour Foods one.")
            t = w.until(t["number"], ("waiting_approval", "completed", "failed"))
            log(case, t)
            if t["action"]:
                print(json.dumps(w.actions()[-1])[:900])
                w.decide(t["action"]["id"])
                log(case, w.until(t["number"], ("completed", "failed")))
                print("sent:", w.sent())
        elif case == "update":
            say(case, "c3", "Have a look into Delta first and then get it put on hold.")
            t = w.until(last())
            log(case, t)
            if t["action"]:
                w.decide(t["action"]["id"])
                log(case, w.until(t["number"], ("completed", "failed")))
                print(w.project("delta"))
        elif case == "report":
            say(case, "c4", "Pull together a written report on Ember from my files.")
            t = w.until(last())
            log(case, t)
            say(case, "c4", "Which task needs my approval?")
            say(case, "c4", "Cancel the workspace report.")
            log(case, w.task(t["number"]))
        elif case == "questions":
            say(case, "c5", "What does the Atlas status report say about testing?")
            say(case, "c5", "When is the Ember deadline?")
    print("resources", w.tasks()["resources"])
finally:
    print("gate", gate("GET", "/__state").get("used"))
    w.stop()
