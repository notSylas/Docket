"""Real-model reproduction of the M8.5 defects (category fixes). Exposed regression material."""
import json, pathlib
from run import World, gate

w = World("fixes", "fixes", files={"data/bursary-draft.md": "Draft wording.\n"},
          documents={"bursary-notes.txt": "The bursary closes on 3 April 2027. Applications need two references.\n"})
out = []


def say(conv, said, channel="typed"):
    r = w.say(conv, said, channel)
    r.pop("proposal", None)
    out.append(r)
    print(json.dumps({k: r.get(k) for k in ("said", "goal", "status", "answer", "calls")})[:380], flush=True)


try:
    say("a", "Is anything of mine still being worked on?")
    say("a", "Why does bread dough need to rest?")
    say("a", "Put that in one sentence.")
    say("b", "Put together a report on Atlas from my files.")
    w.until(1)
    say("b", "Is anything of mine still being worked on?")
    say("c", "Open the bursary notes.")
    say("d", "Stopped speaking.", "voice")
    print(gate("GET", "/__state")["used"])
finally:
    pathlib.Path("fixes.json").write_text(json.dumps(out, indent=1))
    w.stop()
