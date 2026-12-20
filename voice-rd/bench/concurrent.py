"""Run a TTS worker WHILE qwen3:14b generates (local Ollama only). Usage:
  concurrent.py --tag NAME -- <venv-python> bench/tts_worker.py ENGINE VARIANT VOICE ...
Produces results/tts_con_NAME.jsonl (worker output) and results/llm_con_NAME.json (LLM tokens/s, VRAM samples).
Also use `--tag baseline --no-tts --seconds 60` to measure LLM alone."""
import argparse, json, subprocess, threading, time, urllib.request, statistics as st, sys, pathlib, re
ROOT = pathlib.Path(__file__).resolve().parents[1]
ap = argparse.ArgumentParser(); ap.add_argument("--tag", required=True); ap.add_argument("--no-tts", action="store_true")
ap.add_argument("--seconds", type=int, default=60); ap.add_argument("--model", default="qwen3:14b"); ap.add_argument("cmd", nargs="*")
a = ap.parse_args()
PROMPT = ("Write a detailed explanation, in plain prose, of how double-entry bookkeeping works, with several worked "
          "examples of journal entries for a small trading business. Be thorough.")
stop = threading.Event(); llm = []; vram = []
def gen():
    while not stop.is_set():
        body = json.dumps({"model": a.model, "prompt": "/no_think " + PROMPT, "stream": True, "options": {"num_predict": 300, "temperature": 0.3}}).encode()
        req = urllib.request.Request("http://localhost:11434/api/generate", body, {"Content-Type": "application/json"})
        t0 = time.perf_counter(); first = None
        for line in urllib.request.urlopen(req, timeout=300):
            j = json.loads(line)
            if first is None and j.get("response"): first = time.perf_counter() - t0
            if j.get("done"):
                llm.append(dict(tok_s=j["eval_count"] / (j["eval_duration"] / 1e9), prompt_tok_s=(j.get("prompt_eval_count", 0) / max(j.get("prompt_eval_duration", 1) / 1e9, 1e-9)),
                                ttft_s=first, total_s=time.perf_counter() - t0, t=time.time()))
            if stop.is_set(): break
def sample():
    while not stop.is_set():
        try:
            o = subprocess.run(["rocm-smi", "--showmeminfo", "vram", "--json"], capture_output=True, text=True, timeout=10).stdout
            j = json.loads(o); c = j.get("card0") or next(iter(j.values()))
            vram.append(dict(t=time.time(), used_mb=int(c["VRAM Total Used Memory (B)"]) / 1e6))
        except Exception as e: pass
        time.sleep(1)
# warm the model first (not counted)
urllib.request.urlopen(urllib.request.Request("http://localhost:11434/api/generate", json.dumps({"model": a.model, "prompt": "hi", "stream": False, "options": {"num_predict": 4}}).encode(), {"Content-Type": "application/json"}), timeout=300).read()
tg = threading.Thread(target=gen); ts = threading.Thread(target=sample); tg.start(); ts.start()
time.sleep(8)           # let the LLM reach steady generation before the TTS starts
t_start = time.time()
if a.no_tts:
    time.sleep(a.seconds)
else:
    with open(ROOT / f"results/tts_con_{a.tag}.jsonl", "w") as f:
        subprocess.run(a.cmd, stdout=f, stderr=subprocess.DEVNULL, cwd=ROOT)
t_end = time.time(); stop.set(); tg.join(timeout=60); ts.join()
during = [x for x in llm if t_start <= x["t"] <= t_end + 5] or llm
json.dump(dict(tag=a.tag, window_s=t_end - t_start, llm_runs=len(during), llm_tok_s_median=st.median(x["tok_s"] for x in during) if during else None,
               llm_tok_s_all=[round(x["tok_s"], 2) for x in during], vram_max_mb=max((v["used_mb"] for v in vram), default=None),
               vram_min_mb=min((v["used_mb"] for v in vram), default=None)), open(ROOT / f"results/llm_con_{a.tag}.json", "w"), indent=1)
print(open(ROOT / f"results/llm_con_{a.tag}.json").read())
