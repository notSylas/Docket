"""Recorded-audio interruption runs in a simulated room: synthetic user speech (Kokoro), the real capture front end, echo
canceller, recognisers, cancellation and playback queue, and a stub kernel. No device is opened and no model is asked.
  .venv/bin/python tools/interrupt_eval.py OUTDIR [--only NAME,...] [--gains 0,0.3,0.8] [--jobs 3]
It says nothing about a person speaking in a real room."""
import concurrent.futures as cf, json, os, pathlib, subprocess, sys, time, tomllib, wave

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
END = 33.0   # long enough for the reply to finish on its own
ASK = "Hey Kivon, what does the handbook say about the morning routine?"
SLOW = "Hey Kivon, slowly, what does the handbook say about the morning routine?"
# name: (opening request, [(at_seconds, words)], what should happen)
CASES = {
    "control": (ASK, [], "none"),
    "wake_name": (ASK, [(11.0, "Hey Kivon."), (14.5, "What about the ovens?")], "speech"),
    "wake_request": (ASK, [(11.0, "Hey Kivon, what is the deposit?")], "speech"),
    "stop": (ASK, [(11.0, "Stop.")], "speech"),
    "kivon_stop": (ASK, [(13.3, "Kivon, stop.")], "speech"),
    "late_name": (ASK, [(17.0, "Hey Kivon.")], "speech"),
    "plain_question": (ASK, [(11.0, "What about the ovens?")], "open_floor"),
    # A prepared change: the short spoken form, "stop" over it, and "stop" over the whole preview read on request.
    "preview": ("Hey Kivon, send it.", [], "none"),
    "file_preview": ("Hey Kivon, write the file.", [], "none"),
    "preview_stop": ("Hey Kivon, send it.", [(6.0, "Stop.")], "speech"),
    "full_preview_stop": ("Hey Kivon, read the full preview.", [(11.0, "Stop.")], "speech"),
    "full_preview_question": ("Hey Kivon, read the full preview.", [(11.0, "Hey Kivon, what is the deposit?")], "speech"),
    "thinking_stop": (SLOW, [(6.0, "Stop.")], "cancel"),
    "thinking_new": (SLOW, [(6.0, "Hey Kivon, what is the deposit?")], "cancel"),
}


def voice():
    from kokoro_onnx import Kokoro
    k = Kokoro(str(ROOT / "models/kokoro/model.onnx"), str(ROOT / "models/kokoro/voices.npz"))

    def say(text):
        x, rate = k.create(text, voice="am_michael", lang="en-us")
        x = np.asarray(x, np.float32)
        loud = np.flatnonzero(np.abs(x) > 0.01)
        x = x[loud[0]: loud[-1] + 1]
        m = int(len(x) * 16000 / rate)
        return np.interp(np.arange(m) * rate / 16000, np.arange(len(x)), x).astype(np.float32) * 0.8
    return say


def track(say, case, path):
    opening, cuts, _ = CASES[case]
    out, marks = np.zeros(16000 * 60, np.float32), []
    end = 0
    for at, text in [(0.5, opening)] + cuts:
        x, a = say(text), int(at * 16000)
        out[a: a + len(x)] += x
        marks.append({"text": text, "start_ms": at * 1000, "end_ms": (a + len(x)) / 16})
        end = max(end, a + len(x))
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(16000)
        w.writeframes((np.clip(out[: end + 16000], -1, 1) * 32767).astype("<i2").tobytes())
    return marks, (end + 16000) / 16000


def run(out, case, gain, marks, seconds, extra):
    name = f"{case}-g{gain}"
    sock, log, stub_log = out / f"{name}.sock", out / f"{name}.events.jsonl", out / f"{name}.stub.jsonl"
    for p in (sock, log, stub_log):
        p.unlink(missing_ok=True)
    stub = subprocess.Popen([sys.executable, str(ROOT / "tools/stub_kernel.py"), str(sock), str(stub_log)])
    for _ in range(50):
        if sock.exists():
            break
        time.sleep(0.1)
    names = ",".join(tomllib.load(open(ROOT / "kivon/kivon.toml", "rb"))["identity"]["wake_names"])
    cmd = [os.environ.get("VOICE_RD_BIN") or str(ROOT / "runtime/target/release/docket-voice-rd"), "talk", "--answerer", "kernel", "--socket", str(sock),
           "--log", str(log), "--hands-free", "--wake", "on", "--wake-names", names, "--assistant", "Kivon", "--tts", os.environ.get("VOICE_TTS", "supertonic"),
           "--voice", os.environ.get("VOICE_NAME", "F1"), "--partials", "off", "--proactivity", "off", "--input-wav", str(out / f"{case}.wav"),
           "--echo-gain", str(gain), "--tail", str(max(8.0, END - seconds)), *extra]
    env = dict(os.environ)
    with open(out / f"{name}.out", "w") as f:
        subprocess.run(cmd, cwd=ROOT / "runtime", stdin=subprocess.DEVNULL, stdout=f, stderr=f, timeout=150, env=env)
    stub.kill()
    stub.wait()
    return score(case, gain, marks, log, stub_log, max(seconds + 8.0, END) * 1000)


def score(case, gain, marks, log, stub_log, recording_ms):
    ev = [json.loads(l) for l in log.read_text().splitlines()]
    t0 = next(e["t_ms"] for e in ev if e["event"] == "room_start")
    at = lambda e: e["t_ms"] - t0
    stub = [json.loads(l) for l in stub_log.read_text().splitlines()] if stub_log.exists() else []
    expect = CASES[case][2]
    cut = marks[1] if len(marks) > 1 else None
    # The runtime interrupts whatever is left when the recording ends; that is not a detection.
    stops = [e for e in ev if e["event"] in ("interrupted", "stopped") and at(e) < recording_ms - 100]
    first_speech = next((at(e) for e in ev if e["event"] == "speak"), None)
    row = {"case": case, "echo_gain": gain, "expect": expect, "speech_began_ms": first_speech and round(first_speech),
           "turns_sent": [s["body"]["utterance"] for s in stub if s["kind"] == "turn"],
           "cancel_sent": sum(s["kind"] == "cancel" for s in stub)}
    early = [e for e in stops if cut is None or at(e) < cut["start_ms"]]
    row["false_interrupts"] = len(early)
    hits = [e for e in stops if cut and at(e) >= cut["start_ms"]]
    if hits:
        row["stopped_after_word_end_ms"] = round(at(hits[0]) - cut["end_ms"])
        row["silence_after_detection_ms"] = hits[0]["data"].get("silence_ms")
        by = next((e for e in ev if e["event"] in ("voice_interrupt", "barge_in") and at(e) >= cut["start_ms"]), None)
        row["by"] = by and (by["data"].get("by") or by["data"].get("why"))
        old = hits[0]["turn"]
        row["old_speech_resumed"] = any(e["event"] == "speak" and e["turn"] == old and e["t_ms"] > hits[0]["t_ms"] for e in ev)
    row["detected"] = bool(hits)
    row["heard_over"] = [e["data"].get("heard") or e["data"].get("text") for e in ev if e["event"] in ("voice_interrupt", "barge_in", "overlap_ignored")]
    return row


def main():
    out = pathlib.Path(sys.argv[1]).resolve()
    out.mkdir(parents=True, exist_ok=True)
    opt = dict(zip(sys.argv[2::2], sys.argv[3::2]))
    cases = opt["--only"].split(",") if "--only" in opt else list(CASES)
    gains = [float(g) for g in opt.get("--gains", "0,0.3,0.8").split(",")]
    say = voice()
    tracks = {c: track(say, c, out / f"{c}.wav") for c in cases}
    with cf.ThreadPoolExecutor(int(opt.get("--jobs", 3))) as pool:
        jobs = [pool.submit(run, out, c, g, *tracks[c], opt.get("--extra", "").split()) for c in cases for g in gains]
        rows = [j.result() for j in jobs]
    (out / "summary.json").write_text(json.dumps(rows, indent=1))
    for r in rows:
        print(json.dumps(r))


if __name__ == "__main__":
    main()
