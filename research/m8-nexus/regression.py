"""The M7 failures again, with real Qwen4 (the "regression" allowance). Known cases, so not an independent result."""
import json
from run import HERE, World, gate

w = World("regression", "regression")
out = open(HERE / "regression.jsonl", "w")


def say(conv, said):
    r = w.say(conv, said)
    out.write(json.dumps(r) + "\n")
    a = w.actions()
    last = f"{a[-1]['tool']}:{a[-1]['state']}" if a else "-"
    print(f"{said!r} -> {r['status']} goal={r['goal']} tool={r['tool']} action={last} {r['s']}s\n    {r['answer'][:220]!r}")
    return r


try:
    say("r1", "Open the latest deployment email")
    say("r1", "Draft a reply saying I will confirm the on-call person tomorrow")
    say("r1", "Tell her Lena is the on-call person, and send it.")
    say("r2", "Send Priya a note saying I will check it today.")
    say("r2", "The Harbour Foods one.")
    say("r3", "Reply to Priya saying I will send my dates on Friday.")
    say("r3", "Quick aside, what is a good word for very tired?")
    say("r3", "The holiday rota one.")
    say("r4", "Could you open the Atlas report?")
    say("r4", "the budget one")
    print("sent", len(w.sent()), "| waiting:", [(a["tool"], next((v for k, v in a["preview"] if k == "To"), a["target"])) for a in w.actions() if a["state"] == "awaiting_approval"])
finally:
    print("gate", gate("GET", "/__state").get("used"))
    w.stop()
