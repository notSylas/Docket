"""E6: one-variable inference measurements on one model (default qwen3:14b), replaying captured inputs.

Usage: optimize.py WORK EXPERIMENT [model]
  prefix   KV-cache reuse: same prompt twice; same system prompt different document; same context different question
  ctx      num_ctx 4096 / 8192 / 12288 / 16384 on the longest captured prompts (truncation check + latency)
  trim     keep only the first K retrieved chunks (K = all, 8, 5, 3, 2) of the captured context
  residency  cold load vs warm vs after keep_alive expiry (explicit stop) for one short and one long prompt
Output JSON goes to WORK/opt_<experiment>.json. VRAM is polled by the caller (vram sampling script)."""
import json
import re
import subprocess
import sys
from pathlib import Path

import glob
import threading
import time

import ollama

sys.path.insert(0, str(Path(__file__).parent))
from replay import metrics  # noqa: E402

root, exp = Path(sys.argv[1]), sys.argv[2]
model = sys.argv[3] if len(sys.argv) > 3 else "qwen3:14b"
cap = json.loads((root / "captured.json").read_text())


def _gpu():
    cards = [(int(open(f).read()), f.rsplit("/", 1)[0]) for f in glob.glob("/sys/class/drm/card*/device/mem_info_vram_total")]
    return max(cards)[1] + "/mem_info_vram_used"  # read-only sysfs; the discrete GPU has the largest VRAM


_VRAM = {"peak": 0}


def _poll():
    path = _gpu()
    while True:
        _VRAM["peak"] = max(_VRAM["peak"], int(open(path).read()))
        time.sleep(0.25)


threading.Thread(target=_poll, daemon=True).start()


def call_of(qid):
    return next(c for c in cap[qid]["calls"] if not (c["opts"] or {}).get("format"))


def gen(system, prompt, num_ctx=8192, think=True, keep_alive=None, num_predict=4096):
    kw = {"model": model, "system": system, "prompt": prompt, "stream": False,
          "options": {"temperature": 0.6, "num_ctx": num_ctx, "num_predict": num_predict}}
    if think is not None:
        kw["think"] = think
    if keep_alive is not None:
        kw["keep_alive"] = keep_alive
    r = ollama.generate(**kw)
    return {"response": r.response, "thinking_chars": len(getattr(r, "thinking", "") or ""), **metrics(r)}


def secs(d):
    return {k: (round(v / 1e9, 2) if k.endswith("duration") and v else v) for k, v in d.items() if k != "response"}


def unload():
    _VRAM["peak"] = 0
    subprocess.run(["ollama", "stop", model], check=False)
    for _ in range(30):
        if model not in subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout:
            break
        subprocess.run(["sleep", "1"])
    subprocess.run(["sleep", "2"])


out = {"experiment": exp, "model": model, "rows": []}


def row(label, r, **extra):
    out["rows"].append({"label": label, **secs(r), "answer": r["response"][:600], "vram_peak_gib": round(_VRAM["peak"] / 2**30, 2), **extra})
    print(label, secs(r), "vram_peak", round(_VRAM["peak"] / 2**30, 2), flush=True)
    _VRAM["peak"] = 0


if exp == "prefix":
    a01, a02 = call_of("a01"), call_of("a02")
    unload()
    row("a01 cold", gen(a01["system"], a01["prompt"], think=False, num_predict=16))
    row("a01 again (identical request)", gen(a01["system"], a01["prompt"], think=False, num_predict=16))
    row("a02 after a01 (same system prompt, other document)", gen(a02["system"], a02["prompt"], think=False, num_predict=16))
    row("a02 identical request", gen(a02["system"], a02["prompt"], think=False, num_predict=16))
    q = re.search(r"\n\nQuestion: .*", a01["prompt"], re.S).group(0)
    follow = a01["prompt"].replace(q, "\n\nQuestion: Does ERISA affect the choice of law?\n\nAnswer:\n")
    row("a01 context, different question (follow-up on same evidence)", gen(a01["system"], follow, think=False, num_predict=16))
    unload()
    row("a02 cold (after unload)", gen(a02["system"], a02["prompt"], think=False, num_predict=16))
    # same system, question moved FIRST (dynamic text before the context): shows what a bad ordering would cost
    qtext = q.strip()
    body = a01["prompt"].replace(q, "")
    row("a01 reordered (question first), prime", gen(a01["system"], qtext + "\n\n" + body, think=False, num_predict=16))
    follow2 = qtext.replace("Which", "Whichever") + "\n\n" + body
    row("a01 reordered, slightly different question first", gen(a01["system"], follow2, think=False, num_predict=16))
elif exp == "ctx":
    for ctx in (4096, 8192, 12288, 16384):
        unload()
        for qid in ("x02", "a01", "abs1"):
            c = call_of(qid)
            r = gen(c["system"], c["prompt"], num_ctx=ctx, think=True)
            row(f"ctx {ctx} {qid}", r, num_ctx=ctx, qid=qid)
        subprocess.run("ollama ps | tail -1", shell=True)
        out.setdefault("ps", {})[str(ctx)] = subprocess.run(["ollama", "ps"], capture_output=True, text=True).stdout
elif exp == "trim":
    for qid in ("a01", "a02", "a07", "b03", "x02", "r09", "b04", "b05"):
        c = call_of(qid)
        head, rest = c["prompt"].split("Context:\n", 1)
        body, tail = rest.rsplit("\n\nQuestion:", 1)
        chunks = re.split(r"\n\n(?=\[[^\]\n]*#chk_)", body)
        for k in (len(chunks), 8, 5, 3, 2):
            if k > len(chunks) or (k == len(chunks) and out["rows"] and out["rows"][-1].get("qid") == qid and out["rows"][-1].get("k") == k):
                continue
            prompt = head + "Context:\n" + "\n\n".join(chunks[:k]) + "\n\nQuestion:" + tail
            r = gen(c["system"], prompt, think=True)
            row(f"trim {qid} k={k}/{len(chunks)}", r, qid=qid, k=k, total=len(chunks))
elif exp == "residency":
    short, long_ = call_of("abs1"), call_of("x02")
    unload()
    row("cold, long prompt", gen(long_["system"], long_["prompt"], think=False, num_predict=64))
    row("warm, long prompt", gen(long_["system"], long_["prompt"] + " ", think=False, num_predict=64))
    unload()
    row("cold, tiny prompt", gen("Answer in one word.", "Say OK.", think=False, num_predict=8))
    row("warm, tiny prompt", gen("Answer in one word.", "Say OK.", think=False, num_predict=8))
(root / f"opt_{exp}.json").write_text(json.dumps(out, indent=1))
