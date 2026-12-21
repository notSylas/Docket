"""Recorded synthetic speech through the real voice runtime, the real kernel and a real model. No microphone or speaker is
opened. python3 voice_e2e.py NAME BACKEND MODEL -> voice-NAME.json (milliseconds from the end of the spoken request)."""
import importlib.util, json, os, pathlib, subprocess, sys, tomllib, time
H = pathlib.Path(__file__).parent.resolve(); R = H.parents[1]; V = R / "voice-rd"
S = pathlib.Path("/tmp/claude-1000/s/143831081481/scratchpad/m7/voice"); S.mkdir(parents=True, exist_ok=True)
os.environ.setdefault("M65_SCRATCH", str(S))
sys.path.insert(0, str(R / "research/m65-cognition")); sys.path.insert(0, str(V / "tools"))
from world import World, gate
import interrupt_eval as ie

name, backend, model = sys.argv[1:]
CASES = {"files": "Hey Kivon, which of my files talks about the data import?",
         "rename": "Hey Kivon, rename the Delta progress file as Delta week fifty one.",
         "chat": "Hey Kivon, tell me something light before I get back to work."}
gate("POST", "/__mode", {"real": False, "category": None})
w = World(f"voice-{name}", cognition=True)
sh = str(R / "app/kernel.sh")
subprocess.run([sh, "stop", *w.args], env=w.env, check=True, capture_output=True)
subprocess.run([sh, "start", *w.args, "--actions", "--mail", "--web", "--workspace"], env=w.env, check=True, capture_output=True)
gate("POST", "/__mode", {"real": True, "category": "workspace", "backend": backend, "upstream_model": model, "reasoning": "off"})
say = ie.voice(); out = {}
names = ",".join(tomllib.load(open(V / "kivon/kivon.toml", "rb"))["identity"]["wake_names"])
for case, words in CASES.items():
    ie.CASES[case] = (words, [], "none")
    marks, seconds = ie.track(say, case, S / f"{case}.wav")
    log = S / f"{name}-{case}.events.jsonl"; log.unlink(missing_ok=True)
    cmd = f". ./env.sh && exec target/release/docket-voice-rd talk --answerer kernel --socket {w.sock} --log {log} --hands-free --wake on --wake-names '{names}' --assistant Kivon --tts supertonic --voice F1 --partials off --proactivity off --input-wav {S}/{case}.wav --echo-gain 0 --tail 20"
    subprocess.run(["bash", "-c", cmd], cwd=V / "runtime", stdin=subprocess.DEVNULL, capture_output=True, timeout=200)
    ev = [json.loads(l) for l in log.read_text().splitlines()]
    t0 = next(e["t_ms"] for e in ev if e["event"] == "room_start")
    end = marks[0]["end_ms"]
    first = {}
    for e in ev:
        first.setdefault(e["event"], round(e["t_ms"] - t0 - end))
    out[case] = {"said": words, "ms_after_speech_end": first}
    print(case, first)
w.stop()
(H / f"voice-{name}.json").write_text(json.dumps(out, indent=1))
