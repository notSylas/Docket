"""Spoken memory phrases and the reported mishearings as synthetic recorded audio: voice runtime, real recognition, real
daemon (encrypted demo). No microphone or speaker, no language model. Memory and reminders are read back from the service."""
import json, os, pathlib, subprocess, sys

os.environ["MODE"] = "scripted"
os.environ["KERNEL_CAP"] = "0"
import run
from run import m91

V = run.REPO / "voice-rd"
PART = sys.argv[1]   # "memory" (a chain that shares state) or "heard" (independent phrases); the two can run at once
w = run.Product(f"audio-{PART}", "contingency")
wavs = run.SCRATCH / f"audio-wavs-{PART}"
wavs.mkdir(parents=True, exist_ok=True)


def speak(i, text):
    (wavs / f"{i}.json").write_text(json.dumps([[1.0, text]]))
    subprocess.run([str(V / ".venv/bin/python"), str(V / "tools/room_script.py"), str(wavs / f"{i}.json"), str(wavs / f"{i}.wav")], check=True, capture_output=True, timeout=60)
    log = run.SCRATCH / f"audio-{PART}-{i}.jsonl"
    log.unlink(missing_ok=True)
    cmd = (f". ./env.sh && timeout 45 target/release/docket-voice-rd talk --answerer kernel --socket '{w.sock}' --log '{log}' --hands-free --wake on "
           f"--wake-names kivon,kivan,keyvon,keevan,keeven,kiven --assistant Kivon --stt parakeet --tts supertonic --voice F1 --partials off "
           f"--proactivity off --input-wav '{wavs / f'{i}.wav'}' --echo-gain 0 --tail 6")
    subprocess.run(["bash", "-c", cmd], cwd=V / "runtime", capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=50)
    events = [json.loads(l) for l in open(log)] if log.exists() else []
    heard = " ".join(x["data"].get("raw_transcript", "") for x in events if x["event"] == "transcript")
    said = " ".join(x["data"].get("answer", "") for x in events if x["event"] == "result")
    return heard, said


def current():
    return [r["statement"] for r in run.m10.state(w)["records"].values() if r["current"]]


def open_jobs():
    return [j for j in run.m10.state(w)["jobs"].values() if j["open"]]


word = run.m10.word
CASES = [
    ("state", "Hey Kivon, remember that the Atlas testing deadline is January fifteenth.", lambda h, s: "save it" in s.lower() and not current()),
    ("agree", "Hey Kivon, save it.", lambda h, s: any("Atlas" in r for r in current())),
    ("recall", "Hey Kivon, what do you remember about Atlas?", lambda h, s: word("Atlas", s)),
    ("when", "Hey Kivon, when did I tell you that?", lambda h, s: "you told me" in s.lower()),
    ("why", "Hey Kivon, why did you remember this?", lambda h, s: "agreed" in s.lower()),
    ("remind", "Hey Kivon, remind me about the testing deadline.", lambda h, s: "schedule it" in s.lower() and not open_jobs()),
    ("schedule", "Hey Kivon, schedule it.", lambda h, s: len(open_jobs()) == 1),
    ("active", "Hey Kivon, what reminders are active?", lambda h, s: "reminder" in s.lower()),
    ("cancel", "Hey Kivon, cancel that reminder.", lambda h, s: not open_jobs()),
    ("outdated", "Hey Kivon, that's outdated, update it.", lambda h, s: any("Atlas" in r for r in current()) and "what is it now" in s.lower()),
    ("forget", "Hey Kivon, forget that deadline.", lambda h, s: "forget" in s.lower() and any("Atlas" in r for r in current())),
    ("confirm", "Hey Kivon, yes, forget it.", lambda h, s: not current()),
    # Reported mishearings: what the recogniser returns.
    ("data-import", "Hey Kivon, what does the data import step do?", lambda h, s: "data import" in h.lower()),
    ("data-import-2", "Hey Kivon, open the data import report.", lambda h, s: "data import" in h.lower()),
    ("stop-speaking", "Hey Kivon, stop speaking.", lambda h, s: "speaking" in h.lower()),
]

CASES = [c for c in CASES if (c[0].startswith("data-import") or c[0] == "stop-speaking") == (PART == "heard")]
rows = []
try:
    for i, (name, said, ok) in enumerate(CASES):
        heard, spoken = speak(i, said)
        passed = bool(ok(heard, spoken))
        rows.append({"case": name, "said": said, "heard": heard, "ok": passed, "answer": spoken[:600]})
        print(("PASS " if passed else "FAIL ") + name, "| heard:", heard, "|", spoken[:110].replace("\n", " "), flush=True)
finally:
    res = {"passed": sum(r["ok"] for r in rows), "of": len(rows), "used": m91.gate("GET", "/__state")["used"]}
    (run.HERE / f"audio-{PART}.json").write_text(json.dumps({"summary": res, "rows": rows}, indent=1))
    print(res)
    w.stop()
