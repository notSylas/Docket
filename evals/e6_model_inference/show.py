"""Print each config's answer next to the reference for hand grading. Usage: show.py WORK CONFIG [qid ...]"""
import json
import re
import sys
from pathlib import Path

root, name = Path(sys.argv[1]), sys.argv[2]
cap = json.loads((root / "captured.json").read_text())
rep = json.loads((root / f"replay_{name}.json").read_text())
for qid, a in rep["answers"].items():
    if len(sys.argv) > 3 and qid not in sys.argv[3:]:
        continue
    prompt = next(c for c in cap[qid]["calls"] if not (c["opts"] or {}).get("format"))["prompt"]
    tags = re.findall(r"\[[^\[\]]*#chk_[0-9a-f]+\]", a["response"])
    bad = [t for t in tags if t not in prompt]
    text = re.sub(r"<think>.*?</think>", "", a["response"], flags=re.S)
    norm = lambda s: re.sub(r"[\s,]+", " ", s.lower())
    novel = sorted({n for n in re.findall(r"\b\d[\d,.]*\b", re.sub(r"\[[^\]]*\]", "", text)) if n.strip(",.") and norm(n.strip(",.")) not in norm(prompt)})
    print(f"=== {qid} ref: {cap[qid]['reference']}\n{text.strip()[:1100]}\n[citations {len(tags)} unknown {len(bad)}; numbers not in context: {novel}]\n")
