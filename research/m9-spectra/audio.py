"""Recorded-audio visual interactions and cancellation during a look (category audio). Synthetic speech through the voice
runtime into the real daemon; no microphone, no speaker."""
import json, pathlib, subprocess, sys, threading, time
from run import REPO, SCRATCH, World, gate

V = REPO / "voice-rd"
w = World("audio", "audio", vision="image", visual={})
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


def cancelled_look(name, delay):
    """Ask for a look, cancel it after `delay` seconds, and see that nothing is published and the next request runs."""
    before, got = view().get("id"), {}
    body = {"conversation_id": "cancel", "utterance": "What am I looking at?", "request_id": name}
    t = threading.Thread(target=lambda: got.update(w.http("POST", "/v1/kernel/turns", body)[1]))
    used = gate("GET", "/__state")["used"]["audio"]
    t.start()
    time.sleep(delay)
    start = time.time()
    w.http("POST", "/v1/kernel/cancel", {"scope": "task", "request_id": name})
    t.join(30)
    turn = got.get("turn", {})
    ok = turn.get("status") == "cancelled" and view().get("id") == before
    rows.append({"case": name, "cancel_after_s": delay, "returned_after_cancel_s": round(time.time() - start, 3), "status": turn.get("status"),
                 "answer": turn.get("answer"), "generations": gate("GET", "/__state")["used"]["audio"] - used, "ok": ok})
    print(rows[-1], flush=True)


try:
    case(0, "look_before_open", "Hey Kivon, what am I looking at?", lambda s: "capture your screen" in s)
    w.say("set", "Open the browser.")
    w.say("set", "open the visits chart")
    case(1, "look", "Hey Kivon, what am I looking at?", lambda s: "visits" in s or "chart" in s)
    case(2, "chart", "Hey Kivon, explain the chart.", lambda s: "april" in s and "180" in s)
    cancelled_look("cancel-capture", 0.3)
    cancelled_look("cancel-inference", 2.3)
    w.say("set", "open the dashboard")
    w.say("set", "open the control board")
    case(3, "press", "Hey Kivon, press the filter button.", lambda s: "pressed" in s and page().endswith("open=Filter"))
    w.say("set", "open the dashboard")
    w.say("set", "open the site request")
    case(4, "missing", "Hey Kivon, which fields are still missing?", lambda s: "location" in s and "needed by" in s)
    case(5, "back", "Hey Kivon, go back.", lambda s: "went back" in s)
    case(6, "stop", "Hey Kivon, stop speaking.", lambda s: "went back" not in s)
finally:
    res = {"passed": sum(r["ok"] for r in rows), "of": len(rows), "used": gate("GET", "/__state")["used"]}
    pathlib.Path("audio.json").write_text(json.dumps({"summary": res, "rows": rows}, indent=1))
    print(res)
    w.stop()
