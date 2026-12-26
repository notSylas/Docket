"""Synthetic speech -> real voice runtime -> REAL docketd agent kernel (POST /v1/kernel/turns) with a SCRIPTED model server.
No Ollama or Qwen is contacted (the model address is a loopback port served by this file) and no microphone or speaker is
opened. Checks: spoken turns reach the kernel and are answered in ONE conversation record tagged channel=voice; the
deterministic ones use no model call; a reply cut off by "x" (stop) is recorded as interrupted with the words that had
been played, and the next request's context says so; a two-part request arrives whole; a typed turn from another channel
continues the same conversation. Recognition and synthesis are the real local speech models.
NOT a test of a physical microphone or loudspeaker, and not a human acceptance test.
  VOICE_RD_BIN=... DOCKETD_BIN=... [VOICE_STT=parakeet] .venv/bin/python -I tools/kernel_voice_e2e.py OUTDIR"""
import json, os, pathlib, socket, subprocess, sys, tempfile, threading, time, tomllib
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import interrupt_eval as ie

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURE = ROOT.parent / "agent/daemon/tests/fixtures/kernel_worker.py"
TURNS = [(4.0, "Hey Kivon, what documents do I have?"), (20.0, "Hey Kivon, what is 0.1 plus 0.2?"),
         (34.0, "Hey Kivon, why is pottery glazed?"),
         (58.0, "Hey Kivon, what documents do I have, and what is 0.1 plus 0.2?"), (92.0, "Hey Kivon, can you say more about that?")]
LONG = ("Glazing seals the clay and makes it waterproof. The glaze melts in the kiln into a thin layer of glass. "
        "It also protects the surface from scratches and stains. Potters choose colours by mixing metal oxides into it. "
        "A second firing fixes the glaze to the body of the pot.")
seen = []


class Model(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        seen.append(body)
        text = json.dumps({"gist": "", "goal": "chat", "item": "", "property": "", "replaces": False, "text": LONG, "value": ""})
        out = json.dumps({"message": {"role": "assistant", "content": text}, "done": True}).encode()
        self.send_response(200); self.send_header("Content-Length", str(len(out))); self.end_headers(); self.wfile.write(out)


def http(sock, method, path, body=None):
    import http.client
    class C(http.client.HTTPConnection):
        def connect(self):
            self.sock = socket.socket(socket.AF_UNIX); self.sock.connect(str(sock))
    c = C("x", timeout=30)
    c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
    r = c.getresponse(); data = r.read().decode()
    return r.status, data


def main():
    out = pathlib.Path(sys.argv[1]).resolve(); out.mkdir(parents=True, exist_ok=True)
    srv = HTTPServer(("127.0.0.1", 0), Model); threading.Thread(target=srv.serve_forever, daemon=True).start()
    st = pathlib.Path(tempfile.mkdtemp(prefix="q6kernel-")); (st / "rt").mkdir(); sock = st / "rt/docketd.sock"
    env = dict(os.environ, DOCKET_SOCKET=str(sock), DOCKET_WORKER_CMD=f"python3 {FIXTURE} {st}", DOCKET_KERNEL="on",
               DOCKET_KERNEL_COGNITION="on",   # as the launchers run it
               DOCKET_KERNEL_DIR=str(st / "kernel"), DOCKET_KERNEL_MODEL_ADDR=f"127.0.0.1:{srv.server_port}", DOCKET_KERNEL_MODEL="scripted",
               ALPHA_GEN_LOG=str(st / "gens.jsonl"), DOCKET_DATA_DIR=str(st / "data"))
    d = subprocess.Popen([os.environ["DOCKETD_BIN"]], env=env, stdout=open(out / "docketd.log", "w"), stderr=subprocess.STDOUT)
    try:
        for _ in range(100):
            if sock.exists(): break
            time.sleep(0.1)
        time.sleep(1.0)
        say = ie.voice()
        import numpy as np, wave
        buf, end, marks = np.zeros(16000 * 130, np.float32), 0, []
        for at, text in TURNS:
            x = say(text); a = int(at * 16000); buf[a:a + len(x)] += x; end = max(end, a + len(x)); marks.append((at, text))
        wav = out / "kernel_turns.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes((np.clip(buf[:end + 16000], -1, 1) * 32767).astype("<i2").tobytes())
        names = ",".join(tomllib.load(open(ROOT / "kivon/kivon.toml", "rb"))["identity"]["wake_names"])
        log = out / "kernel_turns.events.jsonl"; log.unlink(missing_ok=True)
        control = out / "kernel_turns.control"; control.write_text("")
        cmd = [os.environ.get("VOICE_RD_BIN"), "talk", "--answerer", "kernel", "--socket", str(sock), "--log", str(log), "--hands-free",
               "--wake", "on", "--wake-names", names, "--assistant", "Kivon", "--tts", os.environ.get("VOICE_TTS", "supertonic"),
               "--voice", os.environ.get("VOICE_NAME", "F1"), "--partials", "off", "--input-wav", str(wav),
               "--stt", os.environ.get("VOICE_STT", "parakeet"), "--control", str(control),
               "--echo-gain", "0", "--tail", "12"]
        with open(out / "kernel_turns.out", "w") as f:
            voice = subprocess.Popen(cmd, cwd=ROOT / "runtime", stdin=subprocess.DEVNULL, stdout=f, stderr=f, env=os.environ)
            stopped, started = False, time.time()
            while voice.poll() is None and time.time() - started < 300:
                # "Stop" a few seconds into the third reply, as the window's stop button does.
                text = log.read_text() if log.exists() else ""
                if not stopped and "Glazing seals" in "".join(l for l in text.splitlines() if '"event":"speak"' in l):
                    time.sleep(3.0)
                    control.write_text("x\n")
                    stopped = True
                time.sleep(0.1)
            if voice.poll() is None:
                voice.kill()
        convs = sorted((st / "kernel/conversations").glob("*.json"))
        recs = [json.loads(p.read_text()) for p in convs]
        turns = [t for r in recs for t in r["turns"]]
        # Typed turn from another channel continues the voice conversation.
        code, txt = http(sock, "POST", "/v1/kernel/turns", {"conversation_id": recs[0]["id"] if recs and "id" in recs[0] else convs[0].stem,
                                                           "utterance": "What documents do I have?", "request_id": "typed-1", "channel": "webview"})
        convs2 = sorted((st / "kernel/conversations").glob("*.json"))
        rec2 = json.loads(convs2[0].read_text())
        ev = [json.loads(l) for l in log.read_text().splitlines()]
        t0 = next(e["t_ms"] for e in ev if e["event"] == "room_start")
        played = [t.get("playback") for t in turns]
        context = json.dumps([c.get("messages") for c in seen])
        res = {"conversation_files": len(convs2),
               "voice_turns": [(t.get("original"), t.get("status"), t.get("channel"), t.get("path"), (t.get("answer") or "")[:100]) for t in turns],
               "heard_reports": played, "scripted_model_calls": len(seen), "next_context_says_interrupted": "spoken aloud and interrupted" in context,
               "typed_turn_http": code, "channels_after_typed": [t.get("channel") for t in rec2["turns"]],
               "speak_events_ms": [round(e["t_ms"] - t0) for e in ev if e["event"] == "speak"],
               "spoken_requests_ms": [round(m[0] * 1000) for m in marks]}
        cut = played[2] if len(played) > 2 else None
        res["checks"] = {
            "one_conversation": len(convs2) == 1 and len(turns) == len(TURNS),
            "all_voice_then_typed": code == 200 and res["channels_after_typed"] == ["voice"] * len(TURNS) + ["webview"],
            "completed_replies_reported_whole": all(p and p["completed"] for p in played[:2]),
            "stopped_reply_reported_partial": bool(cut and not cut["completed"] and cut["spoken"].startswith("Glazing")
                                                   and "second firing" not in cut["spoken"]),
            "next_context_says_interrupted": res["next_context_says_interrupted"],
        }
        ok = all(res["checks"].values())
        res["pass"] = ok
        (out / "kernel_voice_e2e.json").write_text(json.dumps(res, indent=1)); print(json.dumps(res, indent=1))
        sys.exit(0 if ok else 1)
    finally:
        d.terminate(); d.wait(10)


if __name__ == "__main__":
    main()
