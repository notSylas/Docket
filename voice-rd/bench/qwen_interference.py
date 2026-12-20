"""qwen3:14b tokens/s alone, and while both recognizers transcribe back to back (worse than real use)."""
import json, pathlib, statistics as st, subprocess, sys, threading, time, urllib.request

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "bench"))
from compare_stt import serve, transcribe

wav = (ROOT / "samples/questions/interest_jane.wav").read_bytes()


def tok_s():
    body = json.dumps({"model": "qwen3:14b", "prompt": "Explain in detail how a budget variance report is prepared.", "stream": False,
                       "think": False, "options": {"num_predict": 300, "temperature": 0, "num_ctx": 8192}}).encode()
    r = json.load(urllib.request.urlopen(urllib.request.Request("http://127.0.0.1:11434/api/generate", body, {"Content-Type": "application/json"}), timeout=300))
    return r["eval_count"] / (r["eval_duration"] / 1e9)


servers = [serve([str(ROOT / "build/whisper.cpp/build/bin/whisper-server"), "-m", str(ROOT / "models/whisper/ggml-small.en.bin"), "-t", "8", "--host", "127.0.0.1"]),
           serve([str(ROOT / ".venv/bin/python"), "-I", str(ROOT / "tools/parakeet_server.py")])]
try:
    tok_s()
    alone = [tok_s() for _ in range(3)]
    stop = threading.Event()

    def busy(port):
        while not stop.is_set():
            transcribe(port, wav)

    threads = [threading.Thread(target=busy, args=(p,)) for _, p in servers]
    for t in threads:
        t.start()
    loaded = [tok_s() for _ in range(3)]
    stop.set()
    for t in threads:
        t.join()
finally:
    for s, _ in servers:
        s.kill()
out = {"alone_tok_s": round(st.median(alone), 1), "both_recognizers_busy_tok_s": round(st.median(loaded), 1)}
(ROOT / "results/qwen_interference.json").write_text(json.dumps(out))
print(out)
