"""E-A1 step 2: score the production fused top-30 with a reranker (arm C: Ollama qwen3, arm D: cross-encoder).

Reads the candidates written by ea1_collect.py (arm A's `base` pool) and writes per-candidate scores. No
retrieval, no ingestion. Rerankers only score ids already in A's authorized pool; the report re-orders ids.

  python ea1_rerank.py --mode llm --collect collect-dev.json --out rerank-llm-dev.json [--model qwen3:14b]
  python ea1_rerank.py --mode ce  --collect collect-dev.json --out rerank-ce-dev.json
Cross-encoder uses the torch/transformers already in the backend venv (no install), CPU only (the venv's
torch is a CUDA build; this machine has an AMD GPU, so CUDA is unavailable -- verified, not assumed).
"""
from __future__ import annotations

import argparse
import json
import math
import os
import resource
import subprocess
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import ea1_common as C  # noqa: E402

CE_MODEL = "BAAI/bge-reranker-base"
CE_REVISION = "2cfc18c9415c912f9d8155881c133215df768a70"
OLLAMA = "http://localhost:11434"
SYSTEM = (
    "You judge search results. Given a question and a passage from a document, answer 'yes' if the passage "
    "contains the specific information (the exact figure, cell, row, name or fact) needed to answer the "
    "question, otherwise answer 'no'. Reply with exactly one word: yes or no."
)  # identical to e4_pool_rerank.py


def rerank_text(c: dict) -> str:
    parts = [c.get("loc") or "", *(c.get("ctx") or []), c["text"]]
    return "\n".join(p for p in parts if p)


def logsumexp(xs):
    if not xs:
        return -50.0
    m = max(xs)
    return m + math.log(sum(math.exp(x - m) for x in xs))


def vram_used() -> int | None:
    try:
        out = subprocess.run(["rocm-smi", "--showmeminfo", "vram"], capture_output=True, text=True, timeout=10).stdout
        for line in out.splitlines():
            if "GPU[0]" in line and "Total Used Memory" in line:
                return int(line.split(":")[-1].strip())
    except Exception:  # noqa: BLE001
        return None
    return None


class VramSampler:
    def __init__(self):
        self.peak = 0
        self.base = vram_used() or 0
        self._stop = False
        self._t = threading.Thread(target=self._run, daemon=True)

    def _run(self):
        while not self._stop:
            v = vram_used()
            if v:
                self.peak = max(self.peak, v)
            time.sleep(1.0)

    def __enter__(self):
        self._t.start()
        return self

    def __exit__(self, *a):
        self._stop = True
        self._t.join(timeout=3)


def run_llm(qs, model, out_path):
    import httpx

    client = httpx.Client()

    def judge(question, passage):
        body = {
            "model": model, "stream": False, "think": False, "logprobs": True, "top_logprobs": 20,
            "options": {"temperature": 0, "num_predict": 1, "num_ctx": 8192},
            "messages": [
                {"role": "system", "content": SYSTEM},
                {"role": "user", "content": f"Question: {question}\n\nPassage:\n{passage}\n\nDoes the passage contain what is needed to answer the question? yes or no:"},
            ],
        }
        r = client.post(f"{OLLAMA}/api/chat", json=body, timeout=300)
        r.raise_for_status()
        tops = r.json()["logprobs"][0]["top_logprobs"]
        yes = [t["logprob"] for t in tops if t["token"].strip().lower() == "yes"]
        no = [t["logprob"] for t in tops if t["token"].strip().lower() == "no"]
        return logsumexp(yes) - logsumexp(no)

    ps = subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout
    t = time.perf_counter()
    judge("warm-up question?", "warm-up passage")  # load time
    load_s = time.perf_counter() - t
    scores, lat = {}, {}
    gpu_t0 = time.perf_counter()
    with VramSampler() as vs:
        for i, r in enumerate(qs):
            if C.GpuLedger.total() + (time.perf_counter() - gpu_t0) > 3300:
                sys.exit("GPU budget exhausted")
            cands = r["arms"]["base"]["cands"]
            t0 = time.perf_counter()
            scores[r["key"]] = [judge(r["question"], rerank_text(c)) for c in cands]
            lat[r["key"]] = time.perf_counter() - t0
            if (i + 1) % 10 == 0:
                print(f"  llm {i+1}/{len(qs)} last={lat[r['key']]:.1f}s", flush=True)
    total = time.perf_counter() - gpu_t0 + load_s
    C.GpuLedger.add(f"rerank llm {model} n={len(qs)}", total)
    return {"mode": "llm", "model": model, "load_s": load_s, "latency": lat, "scores": scores,
            "vram_peak_bytes": vs.peak, "vram_base_bytes": vs.base, "ollama_ps_at_start": ps,
            "config": {"temperature": 0, "think": False, "num_ctx": 8192, "num_predict": 1,
                       "score": "logsumexp(yes)-logsumexp(no) first token", "prompt": "same as e4_pool_rerank.py"}}


def run_ce(qs):
    os.environ.setdefault("HF_HOME", str(C.WORK / "hf"))
    import torch
    from huggingface_hub import snapshot_download
    from transformers import AutoModelForSequenceClassification, AutoTokenizer

    assert not torch.cuda.is_available(), "CUDA unexpectedly available; this experiment records CPU runs"
    t = time.perf_counter()
    path = snapshot_download(CE_MODEL, revision=CE_REVISION,
                             allow_patterns=["config.json", "model.safetensors", "tokenizer*", "sentencepiece*", "special_tokens_map.json"])
    dl_s = time.perf_counter() - t
    size = sum(f.stat().st_size for f in Path(path).rglob("*") if f.is_file() or f.is_symlink() and f.resolve().is_file())
    t = time.perf_counter()
    tok = AutoTokenizer.from_pretrained(path)
    model = AutoModelForSequenceClassification.from_pretrained(path, torch_dtype=torch.float32).eval()
    load_s = time.perf_counter() - t
    batch, max_len = 16, 512
    scores, lat = {}, {}

    def score(question, passages):
        out = []
        for i in range(0, len(passages), batch):
            enc = tok([question] * len(passages[i:i + batch]), passages[i:i + batch], padding=True, truncation="only_second",
                      max_length=max_len, return_tensors="pt")
            with torch.inference_mode():
                out.extend(model(**enc).logits.view(-1).float().tolist())
        return out

    score("warm-up?", ["warm-up passage"])
    for i, r in enumerate(qs):
        cands = r["arms"]["base"]["cands"]
        t0 = time.perf_counter()
        scores[r["key"]] = score(r["question"], [rerank_text(c) for c in cands])
        lat[r["key"]] = time.perf_counter() - t0
        if (i + 1) % 20 == 0:
            print(f"  ce {i+1}/{len(qs)} last={lat[r['key']]:.2f}s", flush=True)
    return {"mode": "ce", "model": CE_MODEL, "revision": CE_REVISION, "license": "MIT (HF model card)", "download_s": dl_s,
            "download_bytes": size, "load_s": load_s, "latency": lat, "scores": scores,
            "peak_rss_mb": resource.getrusage(resource.RUSAGE_SELF).ru_maxrss / 1024,
            "config": {"device": "cpu", "dtype": "float32", "batch": batch, "max_length": max_len,
                       "torch": torch.__version__, "transformers": __import__("transformers").__version__,
                       "threads": torch.get_num_threads(), "score": "logit[0]"}}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", required=True, choices=["llm", "ce"])
    ap.add_argument("--collect", required=True)
    ap.add_argument("--out", required=True)
    ap.add_argument("--model", default="qwen3:14b")
    ap.add_argument("--limit", type=int, default=None)
    a = ap.parse_args()
    data = json.load(open(a.collect))
    qs = data["questions"][: a.limit]
    for r in qs:
        r["key"] = f"{r['set']}|{r['id']}"
    res = run_llm(qs, a.model, a.out) if a.mode == "llm" else run_ce(qs)
    res["role"] = data["role"]
    json.dump(res, open(a.out, "w"))
    print("done", a.mode, "n=", len(qs))


if __name__ == "__main__":
    main()
