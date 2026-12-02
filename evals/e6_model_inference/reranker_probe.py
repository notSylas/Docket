"""E6: can an already-cached relevance cross-encoder (BAAI/bge-reranker-base, offline, CPU) separate the E4 sample's real
incorrect claims from correct ones? Reads the E4 offline sample (private-ish answers; stays outside Git).
Usage: HF_HUB_OFFLINE=1 HF_HOME=<cache> python reranker_probe.py E4_DIR OUT_JSON"""
import json
import sys
from pathlib import Path

import torch
from transformers import AutoModelForSequenceClassification, AutoTokenizer

e4 = Path(sys.argv[1])
sample = [s for s in json.loads((e4 / "sample.json").read_text()) if s["origin"] == "real"]
det = {r["id"]: r for r in json.loads((e4 / "raw_det.json").read_text())}
import os
name = os.environ.get("RERANKER_SNAPSHOT", "BAAI/bge-reranker-base")  # local snapshot dir of the cached model
tok = AutoTokenizer.from_pretrained(name, local_files_only=True)
model = AutoModelForSequenceClassification.from_pretrained(name, local_files_only=True).eval()
rows = []
for s in sample:
    ev = {e["label"]: e["text"] for e in s["evidence"]}
    got = {c["index"]: c for c in det[s["id"]]["claims"]}
    for lab in s["claims"]:
        if lab["support"] == "na":
            continue
        cites = got[lab["index"]].get("citations") or []
        passages = [ev[c] for c in cites if c in ev] or [t for t in ev.values()][:3]
        text = "\n".join(passages)
        with torch.no_grad():
            enc = tok([(lab["text"], text)], truncation=True, max_length=512, return_tensors="pt")
            score = model(**enc).logits[0].item()
        rows.append({"id": s["id"], "index": lab["index"], "label": lab["support"], "error_type": lab["error_type"],
                     "score": round(score, 3), "claim": lab["text"][:120]})
Path(sys.argv[2]).write_text(json.dumps(rows, indent=1))
bad = [r["score"] for r in rows if r["label"] != "supported"]
good = [r["score"] for r in rows if r["label"] == "supported"]
print("incorrect", bad, "\ncorrect min/median/max", min(good), sorted(good)[len(good) // 2], max(good), "n", len(good))
