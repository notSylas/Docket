"""E6.1: what a generation-model switch costs under different resident sets (the embedding model is resident in
production). Conditions per direction, each started from unload_all and a resident source model:
  A  source only                       -> request target
  B  source + embedding resident       -> request target (Ollama default behaviour)
  C  source + embedding, then the app unloads the SOURCE explicitly (keep_alive 0) -> request target (embedding stays)
Usage: python switching_embed.py CAPTURED_JSON OUT_JSON"""

import json
import sys
import time
from pathlib import Path

import switching as s


def unload_one(model):
    t = time.time()
    s.call("/api/generate", {"model": model, "keep_alive": 0, "prompt": ""})
    while any(m[0] == model for m in s.ps()):
        time.sleep(0.1)
    return round(time.time() - t, 2)


def setup(src, with_embed):
    s.unload_all()
    s.gen(src, CAP, "a07", False if src == s.QWEN else None, "setup", 8)
    if with_embed:
        s.embed("setup embed")


def main():
    global CAP
    CAP = json.loads(Path(sys.argv[1]).read_text())
    rows = []
    for rep in range(3):
        for src, dst in [(s.GEMMA, s.QWEN), (s.QWEN, s.GEMMA)]:
            th = False if dst == s.QWEN else None
            for cond in "ABC":
                setup(src, cond != "A")
                before = s.ps()
                extra = None
                if cond == "C":
                    extra = unload_one(src)
                r = s.gen(dst, CAP, "a06", th, f"{cond} {src}->{dst} rep{rep}")
                r.update(cond=cond, src=src, dst=dst, ps_before=before, explicit_unload_s=extra)
                rows.append(r)
    s.unload_all()
    rows.append({"label": "final_ps", "value": s.ps()})
    Path(sys.argv[2]).write_text(json.dumps(rows, indent=1))


if __name__ == "__main__":
    main()
