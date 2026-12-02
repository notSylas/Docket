"""E6.1: model switching / residency economics with short requests (num_predict small), Ollama's own timings,
peak VRAM polled from read-only sysfs per step. Uses captured prompts (E6 captured.json) as realistic prompt shapes.

Usage: python switching.py CAPTURED_JSON OUT_JSON
Never changes server config. Every model is unloaded at the start and at the end. Page cache is NOT dropped, so loads
are warm-page-cache loads (a true cold-disk load would be slower)."""

import glob
import json
import sys
import threading
import time
import urllib.request
from pathlib import Path

API = "http://127.0.0.1:11434"
GEMMA, QWEN, EMBED = "gemma3:12b", "qwen3:14b", "qwen3-embedding:0.6b"


def call(path, body):
    req = urllib.request.Request(API + path, data=json.dumps(body).encode(), headers={"Content-Type": "application/json"})
    return json.loads(urllib.request.urlopen(req, timeout=300).read())


def ps():
    return [
        (m["name"], round(m["size"] / 2**30, 1), round(m.get("size_vram", 0) / 2**30, 1)) for m in call_get("/api/ps")["models"]
    ]


def call_get(path):
    return json.loads(urllib.request.urlopen(API + path, timeout=30).read())


def gpu_path():
    best = max(glob.glob("/sys/class/drm/card*/device/mem_info_vram_total"), key=lambda f: int(Path(f).read_text()))
    return best.replace("total", "used")


class Poll:
    def __init__(self):
        self.path, self.peak, self.run = gpu_path(), 0, True

    def used(self):
        return int(Path(self.path).read_text())

    def _loop(self):
        while self.run:
            self.peak = max(self.peak, self.used())
            time.sleep(0.1)

    def __enter__(self):
        self.peak = self.used()
        self.t = threading.Thread(target=self._loop, daemon=True)
        self.t.start()
        return self

    def __exit__(self, *a):
        self.run = False
        self.t.join()


def unload_all():
    for name, *_ in ps():
        call("/api/generate", {"model": name, "keep_alive": 0, "prompt": ""})
    while ps():
        time.sleep(0.5)
    time.sleep(2)


def gen(model, cap, qid, think, label, num_predict=24):
    c = next(x for x in cap[qid]["calls"] if not (x["opts"] or {}).get("format"))
    body = {
        "model": model,
        "system": c["system"],
        "prompt": c["prompt"],
        "stream": False,
        "options": {"temperature": 0, "num_ctx": 8192, "num_predict": num_predict},
    }
    if think is not None:
        body["think"] = think
    with Poll() as p:
        t = time.time()
        r = call("/api/generate", body)
        wall = time.time() - t
    row = {
        "label": label,
        "model": model,
        "qid": qid,
        "think": think,
        "wall_s": round(wall, 2),
        "load_s": round(r["load_duration"] / 1e9, 2),
        "prompt_eval_tokens": r["prompt_eval_count"],
        "prompt_eval_s": round(r["prompt_eval_duration"] / 1e9, 2),
        "eval_tokens": r["eval_count"],
        "eval_s": round(r["eval_duration"] / 1e9, 2),
        "peak_vram_gib": round(p.peak / 2**30, 2),
        "ps_after": ps(),
    }
    print(json.dumps(row), flush=True)
    return row


def embed(label):
    with Poll() as p:
        t = time.time()
        r = call("/api/embed", {"model": EMBED, "input": "what is the notice period for termination"})
        wall = time.time() - t
    row = {
        "label": label,
        "model": EMBED,
        "wall_s": round(wall, 3),
        "load_s": round(r.get("load_duration", 0) / 1e9, 2),
        "peak_vram_gib": round(p.peak / 2**30, 2),
        "ps_after": ps(),
    }
    print(json.dumps(row), flush=True)
    return row


def main():
    cap = json.loads(Path(sys.argv[1]).read_text())
    rows = []
    unload_all()
    idle = Poll().used() / 2**30
    rows.append({"label": "idle_vram_gib", "value": round(idle, 2)})
    # pass 1
    rows.append(gen(GEMMA, cap, "a07", None, "gemma cold load (a07)"))
    rows.append(gen(GEMMA, cap, "a07", None, "gemma resident, identical prompt (prefix cache)"))
    rows.append(gen(GEMMA, cap, "a06", None, "gemma resident, different document"))
    rows.append(gen(QWEN, cap, "a07", False, "gemma->qwen switch (think off)"))
    rows.append(gen(QWEN, cap, "a06", False, "qwen resident reuse, different document (think off)"))
    rows.append(gen(QWEN, cap, "a06", True, "qwen think off->on, same prompt (same model)", 64))
    rows.append(gen(QWEN, cap, "a06", False, "qwen think on->off, same prompt (same model)"))
    rows.append(gen(QWEN, cap, "a02", True, "qwen resident, new document, think on", 64))
    rows.append(gen(QWEN, cap, "a02", True, "qwen resident, identical prompt repeated, think on", 64))
    rows.append(gen(GEMMA, cap, "a07", None, "qwen->gemma switch"))
    rows.append(gen(QWEN, cap, "a07", False, "gemma->qwen switch #2 (think off)"))
    # qwen cold from nothing
    unload_all()
    rows.append(gen(QWEN, cap, "a07", False, "qwen cold load (a07)"))
    # embedding concurrency
    rows.append(embed("embed model load beside resident qwen"))
    rows.append(embed("embed warm"))
    rows.append(gen(QWEN, cap, "a06", False, "qwen with embed co-resident"))
    rows.append(gen(GEMMA, cap, "a07", None, "qwen+embed resident -> request gemma (evict or co-load?)"))
    rows.append(embed("embed after gemma request"))
    rows.append(gen(QWEN, cap, "a07", False, "gemma+embed -> request qwen"))
    rows.append(embed("embed after qwen request"))
    unload_all()
    rows.append(gen(GEMMA, cap, "a07", None, "gemma cold load repeat"))
    rows.append(embed("embed beside gemma"))
    unload_all()
    rows.append({"label": "final_ps", "value": ps(), "idle_vram_gib": round(Poll().used() / 2**30, 2)})
    Path(sys.argv[2]).write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
