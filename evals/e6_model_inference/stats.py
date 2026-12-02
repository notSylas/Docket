"""E6: latency / throughput / VRAM summary per replay config. Usage: stats.py WORK [config ...]"""
import json
import statistics as st
import sys
from pathlib import Path

root = Path(sys.argv[1])
names = sys.argv[2:] or sorted(p.stem[7:] for p in root.glob("replay_*.json"))
GIB = 2**30
for name in names:
    rep = json.loads((root / f"replay_{name}.json").read_text())
    a = list(rep["answers"].values())
    walls = [x["wall_s"] for x in a]
    tps = [x["eval_count"] / (x["eval_duration"] / 1e9) for x in a if x["eval_duration"]]
    pe = [x["prompt_eval_count"] / (x["prompt_eval_duration"] / 1e9) for x in a if x["prompt_eval_duration"] and x["prompt_eval_count"] > 100]
    think = [x["thinking_chars"] for x in a]
    plans = [x["wall_s"] for x in rep["plans"].values()]
    samples = [int(s) for s in (root / f"vram_samples_{name}.txt").read_text().split()] if (root / f"vram_samples_{name}.txt").exists() else []
    # drop samples taken before the previous model finished unloading
    warm = samples[next((i for i, v in enumerate(samples) if v < 2e9), 0):]
    print(f"{name}: answers n={len(a)} wall median {st.median(walls):.1f}s max {max(walls):.1f}s | gen {st.median(tps):.1f} tok/s | "
          f"prompt-eval {st.median(pe):.0f} tok/s | out tokens median {st.median(x['eval_count'] for x in a):.0f} | "
          f"thinking chars median {st.median(think):.0f} | plan calls median {st.median(plans):.2f}s max {max(plans):.2f}s | "
          f"peak VRAM {max(warm) / GIB:.1f} GiB (incl ~1 GiB desktop)" if warm else f"{name}: no vram samples")
