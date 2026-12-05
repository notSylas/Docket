"""Paired case-level ablation table from replay jsonl files: python ablation_table.py DIR [set ...]"""
import json, statistics, sys
from pathlib import Path
D = Path(sys.argv[1]); SETS = sys.argv[2:] or ["cases_v2", "cases_heldout"]
VARS = ["A0", "A1", "A2", "A2P", "A3"]
def load(s, v):
    return {r["id"]: r for r in map(json.loads, open(D / f"{s}_{v}.jsonl"))}
def outcome(r):
    answered = r["outcome"] == "answered"
    if r["expect"] == "refuse":
        return "CONFIDENT-WRONG(should refuse)" if answered else "refuse-ok"
    if answered:
        return "correct" if r.get("exec_correct") else "CONFIDENT-WRONG"
    return "false-refusal:" + ("engine-safeguard" if r["status"] == "selected" else r["status"])
out = {}
for s in SETS:
    data = {v: load(s, v) for v in VARS}; ids = list(data["A0"])
    print(f"\n=== {s} ===  (answerable: {sum(data['A0'][i]['expect']=='answer' for i in ids)}, refuse-expected: {sum(data['A0'][i]['expect']=='refuse' for i in ids)})")
    print(f"{'id':6}{'':2}" + "".join(f"{v:>34}" for v in VARS))
    for i in ids:
        print(f"{i:6}{'':2}" + "".join(f"{outcome(data[v][i]):>34}" for v in VARS))
    print("-- summary")
    for v in VARS:
        rs = data[v].values(); ans = [r for r in rs if r["expect"] == "answer"]
        correct = sum(outcome(r) == "correct" for r in ans)
        cw = sum(outcome(r).startswith("CONFIDENT-WRONG") for r in rs)
        fr = sum(outcome(r).startswith("false-refusal") for r in ans)
        rec_b = sum(bool(r.get("oracle_in_unbounded")) for r in ans if r.get("expressible")); rec_a = sum(bool(r.get("recall_at_32")) for r in ans if r.get("expressible"))
        top1 = sum(r.get("oracle_rank") == 1 for r in ans if r.get("expressible"))
        feas = sum(bool(r.get("expressible")) for r in ans)
        gen = [r["seconds_generate"] for r in rs if "seconds_generate" in r]; rank = [r["seconds_rank"] for r in rs if "seconds_rank" in r]
        emb = sum(r.get("embed_calls", 0) or 0 for r in rs)
        print(f"{v:4} strict {correct}/{len(ans)}  false-refusal {fr}  confident-wrong {cw}  oracle-feasible {feas}  recall(unbounded) {rec_b}  recall@32 {rec_a}  top1 {top1}  "
              f"median gen {statistics.median(gen)*1000:.0f}ms rank {statistics.median(rank)*1000:.0f}ms  embed-calls {emb}")
    print("-- transitions (from -> to)")
    for a, b in (("A0","A1"),("A1","A2"),("A2","A2P"),("A2P","A3"),("A0","A2P")):
        for i in ids:
            x, y = outcome(data[a][i]), outcome(data[b][i])
            if x != y: print(f"  {a}->{b} {i}: {x}  =>  {y}")
