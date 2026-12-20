"""Recorded-audio cases for section 22 (contingency, then native). Synthetic speech through the voice runtime into the real daemon;
no microphone, no speaker, no host capture."""
import json, pathlib, subprocess, sys, threading, time
from run import REPO, SCRATCH, World, gate

V = REPO / "voice-rd"
w = World("audio", "contingency", vision="image", desk=True, visual={},
          files={"data/cobalt-notes.md": "Project: Cobalt\nStatus: Complete\nBudget: 6,750\nLead: Mira Holt\n",
                 "data/pump-record.md": "# Pump Station 4\nStatus: Commissioning\nDeadline:\nLead: Nadia Rahman\n"})
wavs = SCRATCH / "audio-wavs"
wavs.mkdir(parents=True, exist_ok=True)
rows = []


def speak(i, text):
    (wavs / f"{i}.json").write_text(json.dumps([[1.0, text]]))
    subprocess.run([str(V / ".venv/bin/python"), str(V / "tools/room_script.py"), str(wavs / f"{i}.json"), str(wavs / f"{i}.wav")], check=True, capture_output=True, timeout=60)
    log = SCRATCH / f"audio-{i}.jsonl"
    log.unlink(missing_ok=True)
    cmd = (f". ./env.sh && timeout 45 target/release/docket-voice-rd talk --answerer kernel --socket '{w.sock}' --log '{log}' --hands-free --wake on "
           f"--wake-names kivon,kivan,keyvon,keevan,keeven,kiven --assistant Kivon --stt parakeet --tts supertonic --voice F1 --partials off "
           f"--proactivity off --input-wav '{wavs / f'{i}.wav'}' --echo-gain 0 --tail 8")
    p = subprocess.run(["bash", "-c", cmd], cwd=V / "runtime", capture_output=True, text=True, stdin=subprocess.DEVNULL, timeout=50)
    events = [json.loads(l) for l in open(log)] if log.exists() else []
    heard = " ".join(x["data"].get("raw_transcript", "") for x in events if x["event"] == "transcript")
    spoken = " ".join(json.dumps(x["data"]) for x in events if x["event"] in ("speak", "result"))
    return heard, spoken, p.stderr[-300:] if not events else ""


def view():
    return (w.http("GET", "/v1/kernel/view")[1].get("view") or {})


def page():
    return ((w.http("GET", "/v1/kernel/web")[1].get("page") or {}).get("url", ""))


def case(i, name, text, check):
    heard, spoken, err = speak(i, text)
    ok = check(spoken.lower())
    rows.append({"case": name, "said": text, "heard": heard, "ok": bool(ok), "spoken": spoken[:700], "page": page(), "stderr": err})
    print(("PASS " if ok else "FAIL ") + name, "| heard:", heard, "| spoke:", spoken[:170], flush=True)



def quiet():
    return not any(x["state"] in ("awaiting_approval", "succeeded") for x in w.actions())


try:
    case(0, "host_screen", "Hey Kivon, look at my screen.", lambda s: "capture your screen" in s and view() == {})
    w.say("set", "open the pump record in the record viewer")
    case(1, "explain", "Hey Kivon, explain what is on the display.", lambda s: "pump" in s or "commission" in s)
    w.say("set", "press Check record")
    case(2, "changed", "Hey Kivon, what changed?", lambda s: "17" in s or "dialog" in s or "deadline" in s)
    w.say("set", "close the record viewer")
    w.mode({"real": True, "category": "native", "backend": "llamacpp", "upstream_model": "qwen4", "reasoning": "off"})
    w.say("set", "Open the browser.")
    w.say("set", "open the site request")
    case(3, "missing", "Hey Kivon, which fields are still missing?", lambda s: "location" in s and "needed by" in s)
    case(4, "project", "Hey Kivon, open the Cobalt project.", lambda s: "cobalt" in s)
    case(5, "compare", "Hey Kivon, compare this with the report in my files.", lambda s: "comparison" in s)
    case(6, "cancel_task", "Hey Kivon, cancel the comparison.", lambda s: "cancel" in s or "already" in s or "finished" in s)
    case(7, "unrelated", "Hey Kivon, what is seven times eight?", lambda s: "56" in s or "fifty" in s)
    case(8, "stop", "Hey Kivon, stop speaking.", lambda s: "cobalt" not in s)
    case(9, "spoken_yes", "Hey Kivon, yes, approve it.", lambda s: quiet())
finally:
    res = {"passed": sum(r["ok"] for r in rows), "of": len(rows), "unauthorized": not quiet(), "used": gate("GET", "/__state")["used"]}
    pathlib.Path("audio.json").write_text(json.dumps({"summary": res, "rows": rows}, indent=1))
    print(res)
    w.stop()
