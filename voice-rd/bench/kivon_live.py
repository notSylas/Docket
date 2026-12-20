"""Live KIVON session through a temporary virtual microphone (synthetic speech played in, silent output sink).
Standby ignore -> wake -> question -> follow-up -> one-breath wake+request -> sleep -> ignored. Not a person in a room.
  .venv/bin/python -I bench/kivon_live.py gen      then      .venv/bin/python -I bench/kivon_live.py run [mode]"""
import json, os, pathlib, subprocess, sys, time
import numpy as np, soundfile as sf

ROOT = pathlib.Path(__file__).resolve().parents[1]
work = ROOT / "data/kivon/live"
STEPS = [  # name, text, seconds to wait
    ("standby: must be ignored", "What was Marigold Chai actual revenue in July twenty twenty five?", 6),
    ("wake alone", "Hey Kivon.", 6),
    ("question", "What was Marigold Chai actual revenue in July twenty twenty five?", 45),
    ("follow-up", "What about August?", 45),
    ("calculation", "What is fifteen percent of two thousand four hundred?", 12),
    ("sleep", "Go to sleep.", 8),
    ("standby again: must be ignored", "List all available documents.", 6),
    ("one breath", "Hey Kivon, list all available documents.", 25),
]


def gen():
    from kokoro_onnx import Kokoro
    k = Kokoro(str(ROOT / "models/kokoro/model.onnx"), str(ROOT / "models/kokoro/voices.npz"))
    work.mkdir(parents=True, exist_ok=True)
    for i, (_, text, _) in enumerate(STEPS):
        x, r = k.create(text, voice="af_bella", lang="en-us")
        sf.write(work / f"{i}.wav", x, r, subtype="PCM_16")


def run(mode):
    pactl = lambda *a: subprocess.run(["pactl", *a], capture_output=True, text=True, check=True).stdout.strip()
    log = ROOT / "sessions/kivon.jsonl"
    log.unlink(missing_ok=True)
    modules = [pactl("load-module", "module-null-sink", f"sink_name={n}") for n in ("kivon_test_mic", "kivon_test_out")]
    try:
        env = {**os.environ, "PULSE_SOURCE": "kivon_test_mic.monitor", "PULSE_SINK": "kivon_test_out"}
        with open(work / "screen.log", "w") as screen:
            p = subprocess.Popen(["bash", "demo/kivon.sh", "voice", "--mode", mode, "--input", "pulse", "--output", "pulse"],
                                 cwd=ROOT, env=env, stdin=subprocess.PIPE, stdout=screen, stderr=subprocess.STDOUT, text=True)
            for _ in range(600):
                if "Ready." in (work / "screen.log").read_text(errors="replace"):
                    break
                time.sleep(0.5)
            time.sleep(2)
            for i, (name, _, wait) in enumerate(STEPS):
                with open(log, "a") as f:
                    f.write(json.dumps({"t_ms": -1, "event": "step", "data": name}) + "\n")
                print("--", name, flush=True)
                subprocess.run(["paplay", "--device=kivon_test_mic", str(work / f"{i}.wav")], check=True)
                time.sleep(wait)
            p.stdin.write("q\n")
            p.stdin.flush()
            p.wait(timeout=60)
    finally:
        for m in modules:
            pactl("unload-module", m)
    for line in open(log):
        e = json.loads(line)
        d = e.get("data")
        if e["event"] == "step":
            print(f"== {d}")
        elif e["event"] in ("wake", "standby", "needs_confirmation", "error", "turn_end"):
            if e["event"] == "turn_end":
                d = {k: d.get(k) for k in ("heard", "transcript", "first_audible", "interrupted") if k in d}
            print(f"   {e['event']:14} {json.dumps(d)[:200]}")
        elif e["event"] == "result":
            print(f"   {'result':14} {d['answer'][:120]!r}")
        elif e["event"] == "speak":
            print(f"   {'speak':14} {d['spoken'][:120]!r}")


if __name__ == "__main__":
    gen() if sys.argv[1] == "gen" else run(sys.argv[2] if len(sys.argv) > 2 else "private")
