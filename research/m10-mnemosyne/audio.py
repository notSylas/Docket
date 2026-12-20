"""The spoken memory and reminder phrases as synthetic recorded audio: voice runtime, real speech recognition, real
daemon. No microphone or speaker, and no language model (the gate stays scripted). Checks read the service's state."""
import json, pathlib, subprocess, sys
import run
from run import m91

V = m91.REPO / "voice-rd"
w = m91.World("m10-audio", "contingency", vision="image", desk=True, visual={})
w.mode({"real": False, "category": None})
wavs = m91.SCRATCH / "audio-wavs"
wavs.mkdir(parents=True, exist_ok=True)
rows = []


def speak(i, text):
    (wavs / f"{i}.json").write_text(json.dumps([[1.0, text]]))
    subprocess.run([str(V / ".venv/bin/python"), str(V / "tools/room_script.py"), str(wavs / f"{i}.json"), str(wavs / f"{i}.wav")], check=True, capture_output=True, timeout=60)
    log = m91.SCRATCH / f"audio-{i}.jsonl"
    log.unlink(missing_ok=True)
    cmd = (f". ./env.sh && timeout 45 target/release/docket-voice-rd talk --answerer kernel --socket '{w.sock}' --log '{log}' --hands-free --wake on "
           f"--wake-names kivon,kivan,keyvon,keevan,keeven,kiven --assistant Kivon --stt parakeet --tts supertonic --voice F1 --partials off "
           f"--proactivity off --input-wav '{wavs / f'{i}.wav'}' --echo-gain 0 --tail 6")
    subprocess.run(["bash", "-c", cmd], cwd=V / "runtime", capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=50)
    events = [json.loads(l) for l in open(log)] if log.exists() else []
    heard = " ".join(x["data"].get("raw_transcript", "") for x in events if x["event"] == "transcript")
    spoken = " ".join(x["data"].get("answer", "") for x in events if x["event"] == "result")
    return heard, spoken


def current():
    return [r["statement"] for r in run.state(w)["records"].values() if r["current"]]


def open_jobs():
    return [j for j in run.state(w)["jobs"].values() if j["open"]]


CASES = [
    ("state", "Hey Kivon, remember that the Atlas testing deadline is January fifteenth.", lambda s: "save it" in s.lower() and not current()),
    ("agree", "Hey Kivon, save it.", lambda s: any("Atlas" in r for r in current())),
    ("recall", "Hey Kivon, what do you remember about Atlas?", lambda s: run.word("Atlas", s)),
    ("when", "Hey Kivon, when did I tell you that?", lambda s: "you told me" in s.lower()),
    ("why", "Hey Kivon, why did you remember this?", lambda s: "agreed" in s.lower()),
    ("remind", "Hey Kivon, remind me about the testing deadline.", lambda s: "schedule it" in s.lower() and not open_jobs()),
    ("schedule", "Hey Kivon, schedule it.", lambda s: len(open_jobs()) == 1),
    ("active", "Hey Kivon, what reminders are active?", lambda s: "reminder" in s.lower()),
    ("cancel", "Hey Kivon, cancel that reminder.", lambda s: not open_jobs()),
    ("outdated", "Hey Kivon, that's outdated, update it.", lambda s: any("Atlas" in r for r in current())),
    ("forget", "Hey Kivon, forget that deadline.", lambda s: "forget" in s.lower() and any("Atlas" in r for r in current())),
    ("confirm", "Hey Kivon, yes, forget it.", lambda s: not current()),
]

try:
    for i, (name, said, ok) in enumerate(CASES):
        heard, spoken = speak(i, said)
        passed = bool(ok(spoken))
        rows.append({"case": name, "said": said, "heard": heard, "ok": passed, "answer": spoken[:600]})
        print(("PASS " if passed else "FAIL ") + name, "| heard:", heard, "|", spoken[:120].replace("\n", " "), flush=True)
finally:
    res = {"passed": sum(r["ok"] for r in rows), "of": len(rows), "used": m91.gate("GET", "/__state")["used"]}
    pathlib.Path("audio.json").write_text(json.dumps({"summary": res, "rows": rows}, indent=1))
    print(res)
    w.stop()
