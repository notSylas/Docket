"""E6: replay captured model inputs into one model configuration and record outputs and Ollama's own timings.

Usage: python replay.py WORK CONFIG_NAME MODEL THINK(on|off|none) [num_ctx] [repeat]
Holds retrieval fixed: every config receives byte-identical system/prompt/options from WORK/captured.json.
Writes WORK/replay_<CONFIG_NAME>.json. Peak VRAM is polled by a separate read-only sysfs loop (vram.sh)."""
import json
import sys
import time
from pathlib import Path

import ollama

HERE = Path(__file__).parent


def is_answer_call(call: dict) -> bool:
    return not (call["opts"] or {}).get("format")


def metrics(r) -> dict:
    keys = ("total_duration", "load_duration", "prompt_eval_count", "prompt_eval_duration", "eval_count", "eval_duration")
    return {k: getattr(r, k, None) for k in keys}


def run_one(model, system, prompt, options, think, keep_alive=None, fmt=None):
    kw = {"model": model, "system": system, "prompt": prompt, "options": options, "stream": False}
    if think is not None:
        kw["think"] = think
    if fmt:
        kw["format"] = fmt
    if keep_alive is not None:
        kw["keep_alive"] = keep_alive
    started = time.time()
    r = ollama.generate(**kw)
    wall = round(time.time() - started, 2)
    return {"response": r.response, "thinking_chars": len(getattr(r, "thinking", "") or ""), "wall_s": wall, **metrics(r)}


def main() -> None:
    root, name, model, think = Path(sys.argv[1]), sys.argv[2], sys.argv[3], sys.argv[4]
    num_ctx = int(sys.argv[5]) if len(sys.argv) > 5 else 8192
    spec = json.loads((HERE / "spec.json").read_text())
    cap = json.loads((root / "captured.json").read_text())
    think_v = {"on": True, "off": False, "none": None}[think]
    out = {"config": name, "model": model, "think": think, "num_ctx": num_ctx, "answers": {}, "plans": {}}
    for qid in spec["generation_questions"]:
        calls = [c for c in cap[qid]["calls"] if is_answer_call(c)]
        if not calls:
            continue
        call = calls[0]  # the first answer call (later ones are citation-repair retries)
        opts = {"temperature": 0.6, "num_ctx": num_ctx, "num_predict": 4096}
        res = run_one(model, call["system"], call["prompt"], opts, think_v)
        out["answers"][qid] = res
        print(name, qid, res["wall_s"], res["eval_count"], res["response"][:90].replace("\n", " "), flush=True)
    for qid in spec["plan_questions"]:
        calls = [c for c in cap[qid]["calls"] if not is_answer_call(c)]
        if not calls:
            continue
        call = calls[0]
        opts = {"temperature": 0.0, "num_predict": 384, "num_ctx": num_ctx}
        res = run_one(model, call["system"], call["prompt"], opts, False if think_v is not None else None, fmt="json")
        out["plans"][qid] = res
        print(name, "plan", qid, res["wall_s"], res["response"][:110].replace("\n", " "), flush=True)
    (root / f"replay_{name}.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
