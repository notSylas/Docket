"""Synthetic speech -> real voice runtime -> REAL docketd agent kernel (POST /v1/kernel/turns) with a SCRIPTED model server.
No Ollama or Qwen is contacted (the model address is a loopback port served by this file) and no microphone or speaker is
opened. Checks: three spoken turns reach the kernel and are answered; the deterministic ones use no model call; one spoken
turn uses exactly one scripted call; all turns land in ONE conversation record tagged channel=voice; a typed turn from another
channel continues the same conversation.   Not a human acceptance test.
  VOICE_RD_ROOT=... VOICE_RD_BIN=... DOCKETD_BIN=... .venv/bin/python -I tools/kernel_voice_e2e.py OUTDIR"""
import json, os, pathlib, socket, subprocess, sys, tempfile, threading, time, tomllib
from http.server import BaseHTTPRequestHandler, HTTPServer

sys.path.insert(0, str(pathlib.Path(__file__).parent))
import interrupt_eval as ie

ROOT = pathlib.Path(__file__).resolve().parents[1]
FIXTURE = ROOT.parents[1] / "crates/docketd/tests/fixtures/kernel_worker.py"
TURNS = [(0.5, "Hey Kivon, what documents do I have?"), (14.0, "Hey Kivon, what is 0.1 plus 0.2?"),
         (28.0, "Hey Kivon, why is pottery glazed?")]
seen = []


class Model(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        seen.append(body)
        text = json.dumps({"action": "reply", "relation": "new", "text": "Glazing seals the clay and makes it waterproof.", "uses": "none"})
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
        buf, end, marks = np.zeros(16000 * 80, np.float32), 0, []
        for at, text in TURNS:
            x = say(text); a = int(at * 16000); buf[a:a + len(x)] += x; end = max(end, a + len(x)); marks.append((at, text))
        wav = out / "kernel_turns.wav"
        with wave.open(str(wav), "wb") as w:
            w.setnchannels(1); w.setsampwidth(2); w.setframerate(16000)
            w.writeframes((np.clip(buf[:end + 16000], -1, 1) * 32767).astype("<i2").tobytes())
        names = ",".join(tomllib.load(open(ROOT / "kivon/kivon.toml", "rb"))["identity"]["wake_names"])
        log = out / "kernel_turns.events.jsonl"; log.unlink(missing_ok=True)
        cmd = [os.environ.get("VOICE_RD_BIN"), "talk", "--answerer", "kernel", "--socket", str(sock), "--log", str(log), "--hands-free",
               "--wake", "on", "--wake-names", names, "--assistant", "Kivon", "--tts", os.environ.get("VOICE_TTS", "supertonic"),
               "--voice", os.environ.get("VOICE_NAME", "F1"), "--partials", "off", "--proactivity", "off", "--input-wav", str(wav),
               "--echo-gain", "0", "--tail", "12"]
        with open(out / "kernel_turns.out", "w") as f:
            subprocess.run(cmd, cwd=ROOT / "runtime", stdin=subprocess.DEVNULL, stdout=f, stderr=f, timeout=240, env=os.environ)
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
        res = {"conversation_files": len(convs2), "voice_turns": [(t.get("utterance") or t.get("heard"), t.get("status"), t.get("channel"), t.get("path"), (t.get("answer") or "")[:80]) for t in turns],
               "scripted_model_calls": len(seen), "typed_turn_http": code, "channels_after_typed": [t.get("channel") for t in rec2["turns"]],
               "speak_events_ms": [round(e["t_ms"] - t0) for e in ev if e["event"] == "speak"],
               "spoken_requests_ms": [round(m[0] * 1000) for m in marks]}
        ok = (len(convs2) == 1 and len(turns) == 3 and res["scripted_model_calls"] == 1 and code == 200
              and res["channels_after_typed"] == ["voice"] * 3 + ["webview"] and len(res["speak_events_ms"]) == 3)
        res["pass"] = ok
        (out / "kernel_voice_e2e.json").write_text(json.dumps(res, indent=1)); print(json.dumps(res, indent=1))
        sys.exit(0 if ok else 1)
    finally:
        d.terminate(); d.wait(10)


if __name__ == "__main__":
    main()
