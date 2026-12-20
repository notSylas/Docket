"""Hands-free session against the real daemon with a temporary silent virtual microphone: speech is played into it.
Exercises capture, resampling, VAD (loud then very quiet), turn model, both recognizers, spoken clarification and mute.
Not a substitute for a person at a real microphone. Needs demo/scratch-env.sh and a running docketd."""
import json, os, pathlib, subprocess, sys, time

import numpy as np, soundfile as sf

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "bench"))
work = ROOT / "data/handsfree"
work.mkdir(parents=True, exist_ok=True)
log = work / "events.jsonl"
log.unlink(missing_ok=True)


def level(src, dbfs, name):
    x, r = sf.read(ROOT / src, dtype="float32")
    x = x * 10 ** ((dbfs - 20 * np.log10(np.sqrt(np.mean(x[np.abs(x) > 0.01] ** 2)))) / 20)
    sf.write(work / name, np.clip(x, -0.99, 0.99), r, subtype="PCM_16")
    return work / name


steps = [("loud question", level("samples/stt_controls/kitten-mini-Martha/21.wav", -12, "loud.wav"), 40),
         ("very quiet question", level("samples/stt_controls/kitten-mini-Martha/15.wav", -45, "quiet.wav"), 40),
         ("disagreement", level("samples/stt_controls/pocket-charles/06.wav", -20, "crore.wav"), 14),
         ("spoken reply", None, 75),
         ("unfinished sentence", level("samples/stt_controls/kokoro-am_adam/02.wav", -20, "cut.wav"), 25)]
x, r = sf.read(work / "cut.wav", dtype="float32")
sf.write(work / "cut.wav", x[: int(len(x) * 0.5)], r, subtype="PCM_16")
reply = ROOT / "samples/replies/first.wav"

pactl = lambda *a: subprocess.run(["pactl", *a], capture_output=True, text=True, check=True).stdout.strip()
module = pactl("load-module", "module-null-sink", "sink_name=docket_test_mic")
silent_out = pactl("load-module", "module-null-sink", "sink_name=docket_test_out")
try:
    env = {**os.environ, "PULSE_SOURCE": "docket_test_mic.monitor", "PULSE_SINK": "docket_test_out"}
    p = subprocess.Popen([str(ROOT / "runtime/target/release/docket-voice-rd"), "talk", "--hands-free", "--input", "pulse", "--output", "pulse",
                          "--log", str(log), "--keep-audio", str(work / "kept")], cwd=ROOT, env=env, stdin=subprocess.PIPE,
                         stdout=open(work / "screen.log", "w"), stderr=subprocess.STDOUT, text=True)
    time.sleep(12)
    for name, wav, wait in steps:
        print("--", name, flush=True)
        subprocess.run(["paplay", "--device=docket_test_mic", str(wav or reply)], check=True)
        time.sleep(wait)
    p.stdin.write("q\n")
    p.stdin.flush()
    p.wait(timeout=60)
finally:
    pactl("unload-module", module)
    pactl("unload-module", silent_out)

for line in open(log):
    e = json.loads(line)
    d = e.get("data")
    if e["event"] in ("utterance_audio", "utterance_held", "needs_confirmation", "transcript_decision", "interrupted", "error"):
        print(f'{e["t_ms"] / 1000:7.1f}s {e["event"]:20} {json.dumps(d)[:230]}')
    elif e["event"] == "transcript":
        print(f'{e["t_ms"] / 1000:7.1f}s {"transcript":20} {d["text"]!r} risks={d["risks"]}')
    elif e["event"] == "result":
        print(f'{e["t_ms"] / 1000:7.1f}s {"result":20} abstained={d["abstained"]} {d["answer"][:110]!r}')
