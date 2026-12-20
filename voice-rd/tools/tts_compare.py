"""The three menu voices on the same ten kinds of reply, through the runtime's own composer and server commands.

Measures first audio, real-time factor and cancellation, then re-transcribes every take with the two recognisers to flag
dropped or changed words. A recogniser can be wrong, so a flag means "listen to this one"; it is not a naturalness grade.
Writes samples/rc_preview/<voice>/<category>.wav. No model other than the speech models runs.
"""
import json, os, pathlib, subprocess, sys, time, urllib.parse, urllib.request, wave

import numpy as np

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tools"))
from norm_worker import handle
from stt_eval import Server, edits, words

REPLIES = {
    "01_greeting": "Good evening. I'm here whenever you want to start.",
    "02_factual": "The notice period in the supplier agreement is 30 days.",
    "03_clarification": "Do you mean the March figure, or the whole first quarter?",
    "04_comparison": "April's revenue was $750 higher than March's, a rise of 7.2%.",
    "05_technical": "The model runs on the graphics card and uses about 9.3 GB of memory while it is loaded.",
    "06_apology": "Sorry, I misunderstood that. Tell me once more which month you meant.",
    "07_contract": "According to the supplier agreement, either party may end it with 30 days' written notice. Payment is due within 15 days of the invoice.",
    "08_observation": "One thing worth checking: costs rose faster than revenue between March and April.",
    "09_long": "The handbook sets out three things. Leave has to be requested two weeks ahead. Expenses need a receipt and are paid with the next salary. "
               "Remote work is allowed for two days a week, but not during the first month.",
    "10_closing": "All right. The meeting is at 3.30 pm, and the total is ₹12,34,567. Speak soon.",
}
VOICES = {
    "pocket-george": [str(ROOT / ".venv-pocket/bin/python"), "-I", "-m", "pocket_tts", "serve", "--language", "english_2026-10", "--default-voice", "george"],
    "kokoro-af_heart": [str(ROOT / ".venv/bin/python"), "-I", str(ROOT / "tools/kokoro_server.py"), "--voice", "af_heart"],
    "kitten-mini-Eleanor": [str(ROOT / ".venv-kitten/bin/python"), "-I", str(ROOT / "tools/voice_server.py"), "kitten-mini", "Eleanor"],
    "supertonic-F1": [str(ROOT / ".venv-supertonic/bin/python"), "-I", str(ROOT / "tools/supertonic_server.py"), "--voice", "F1"],
    "supertonic-M1": [str(ROOT / ".venv-supertonic/bin/python"), "-I", str(ROOT / "tools/supertonic_server.py"), "--voice", "M1"],
    "chatterbox-nano": [str(ROOT / ".venv-cbox/bin/python"), "-I", str(ROOT / "tools/voice_server.py"), "chatterbox-nano", "builtin"],
    "chatterbox-turbo": [str(ROOT / ".venv-cbox/bin/python"), "-I", str(ROOT / "tools/voice_server.py"), "chatterbox-turbo", "builtin"],
}
ONLY = sys.argv[1:]          # voice names to measure (default: all); results are merged into the report file
ENV = {**os.environ, "HF_HOME": str(ROOT / "models/hf"), "HF_HUB_OFFLINE": "1"}
ENV.pop("HF_TOKEN", None)


def cpu_seconds(pid):
    fields = open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()
    return (int(fields[11]) + int(fields[12])) / os.sysconf("SC_CLK_TCK")


def request(port, text):
    data = urllib.parse.urlencode({"text": text}).encode()
    return urllib.request.urlopen(urllib.request.Request(f"http://127.0.0.1:{port}/tts", data), timeout=120)


def synthesize(port, text):
    """(samples at 24 kHz, seconds to the first audio bytes, total seconds)."""
    t = time.time()
    with request(port, text) as r:
        buf, first = bytearray(), None
        while block := r.read1(4096):
            buf += block
            if first is None and len(buf) > 44:
                first = time.time() - t
    raw = bytes(buf[buf.index(b"data") + 8:])
    return np.frombuffer(raw[: len(raw) // 2 * 2], dtype="<i2").astype(np.float32) / 32768, first, time.time() - t


def to16k(x):
    n = int(len(x) * 16000 / 24000)
    return np.interp(np.arange(n) * 1.5, np.arange(len(x)), x).astype(np.float32)


def main():
    spoken = {}
    for k, text in REPLIES.items():
        out = handle({"op": "tts", "text": text})
        assert out["spoken"], (k, out["issues"])
        spoken[k] = out["spoken"]
    takes, report = {}, {}
    chosen = {n: c for n, c in VOICES.items() if not ONLY or n in ONLY}
    for i, (name, cmd) in enumerate(chosen.items()):
        port = 8820 + i
        extra = ["--host", "127.0.0.1", "--port", str(port)] if "pocket_tts" in cmd else ["--port", str(port)]
        t = time.time()
        p = subprocess.Popen(cmd + extra, cwd=ROOT, env=ENV, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            while True:
                assert p.poll() is None, f"{name} exited"
                try:
                    synthesize(port, "Ready.")
                    break
                except OSError:
                    time.sleep(0.2)
                    assert time.time() - t < 120, f"{name} did not start"
            load = time.time() - t
            cpu0, audio_s = cpu_seconds(p.pid), 0.0
            out_dir = ROOT / "samples/rc_preview" / name
            out_dir.mkdir(parents=True, exist_ok=True)
            firsts, rtfs = [], []
            for k in REPLIES:
                x, first, total = synthesize(port, spoken[k])
                firsts.append(first), rtfs.append(total / (len(x) / 24000))
                takes[name, k] = x
                audio_s += len(x) / 24000
                with wave.open(str(out_dir / f"{k}.wav"), "wb") as w:
                    w.setnchannels(1), w.setsampwidth(2), w.setframerate(24000)
                    w.writeframes((np.clip(x, -1, 1) * 32767).astype("<i2").tobytes())
            cpu_per_audio = (cpu_seconds(p.pid) - cpu0) / audio_s
            # Cancellation: drop the connection after the first audio, then time how long until the next reply starts.
            r = request(port, spoken["09_long"])
            r.read1(4096)
            r.close()
            _, after_cancel, _ = synthesize(port, "Ready.")
            rss = next(int(l.split()[1]) // 1024 for l in open(f"/proc/{p.pid}/status") if l.startswith("VmRSS"))
            report[name] = {"load_s": round(load, 1), "first_audio_ms_p50": round(1000 * float(np.median(firsts))),
                            "first_audio_ms_max": round(1000 * max(firsts)), "real_time_factor_p50": round(float(np.median(rtfs)), 3),
                            "next_reply_after_cancel_ms": round(1000 * after_cancel), "rss_mb": rss, "cpu_seconds_per_audio_second": round(cpu_per_audio, 2),
                            "peak_clipped_samples": int(sum((np.abs(takes[name, k]) > .999).sum() for k in REPLIES)),
                            "loudness_dbfs": round(float(np.median([20 * np.log10(np.sqrt(np.mean(takes[name, k] ** 2)) + 1e-9) for k in REPLIES])), 1)}
        finally:
            p.terminate()
            p.wait(10)
    for j, stt in enumerate(["turboq5-hip", "parakeet-cpu"]):
        srv = Server(stt, 8830 + j)
        try:
            for name in chosen:
                errs = total = 0
                flagged = {}
                for k in REPLIES:
                    hyp = srv.ask(to16k(takes[name, k]))
                    said = handle({"op": "tts", "text": hyp})["spoken"] or hyp   # numbers back to words for a like-for-like count
                    r, h = words(spoken[k]), words(said)
                    e = edits(r, h)
                    errs, total = errs + e, total + len(r)
                    if e / len(r) > 0.12:
                        flagged[k] = hyp
                report[name][f"roundtrip_wer_{stt.split('-')[0]}"] = round(errs / total, 4)
                report[name][f"flagged_{stt.split('-')[0]}"] = flagged
        finally:
            srv.stop()
    out = ROOT / "results/tts_compare.json"
    before = json.loads(out.read_text())["voices"] if out.is_file() and ONLY else {}
    out.write_text(json.dumps({"spoken": spoken, "voices": before | report}, indent=1, ensure_ascii=False))
    print(json.dumps(report, indent=1, ensure_ascii=False))


if __name__ == "__main__":
    main()
