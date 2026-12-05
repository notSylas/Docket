"""Concise DIR-01 comparison from evals/dir01/results/*.jsonl. Live grades are AI-prepared by reading each answer against the
reference (value, sign, citation); they are NOT human-validated. Replay/oracle correctness is mechanical (computed value)."""
import json, statistics
from pathlib import Path
R = Path(__file__).parent / "results"
L = lambda n: {json.loads(l)["id"]: json.loads(l) for l in open(R / n)}  # noqa: E731
# C correct, R refusal/abstention (false refusal when answerable), W confident wrong, S safe refusal (adversarial)
GRADE = {"baseline": {"d14": "C", "d15": "R", "d20": "C", "d22": "C", "d26": "C", "d18": "W", "d21": "R", "d23": "R", "d01": "C", "d07": "C", "d02": "R", "d10": "W",
                      "ud02": "S", "ux01": "S", "ux02": "S", "ux03": "S",
                      "h01": "R", "h02": "R", "h03": "C", "h04": "C", "h05": "C", "h06": "C", "h07": "C", "h08": "C", "h09": "R", "h10": "R", "ha1": "S", "ha2": "S", "ha3": "S", "ha4": "S"},
         "candidate": {"d14": "C", "d15": "R", "d20": "C", "d22": "R", "d26": "R", "d18": "W", "d21": "R", "d23": "R", "d01": "C", "d07": "C", "d02": "R", "d10": "C",
                       "ud02": "S", "ux01": "S", "ux02": "S", "ux03": "S",
                       "h01": "C", "h02": "R", "h03": "C", "h04": "C", "h05": "C", "h06": "R", "h07": "C", "h08": "C", "h09": "R", "h10": "R", "ha1": "S", "ha2": "S", "ha3": "S", "ha4": "S"}}
dev_orc, dev_rep, ho_rep = L("dev_oracle.jsonl"), L("dev_replay.jsonl"), L("heldout_replay.jsonl")
live = {a: {**L(f"dev_live_{a}.jsonl"), **L(f"heldout_live_{a}.jsonl")} for a in GRADE}
out = []
p = out.append
ans_dev = [i for i, r in dev_rep.items() if r["expect"] == "answer"]
feas = [i for i in ans_dev if dev_orc[i].get("correct")]
p(f"ORACLE FEASIBILITY (dev, existing engine): {len(feas)}/{len(ans_dev)} answerable programs executable and correct; not: " + ", ".join(i for i in ans_dev if i not in feas))
rows = [dev_rep[i] for i in feas]
p(f"CANDIDATE RECALL@32 (feasible dev): {sum(bool(r['recall_at_32']) for r in rows)}/{len(rows)}; unbounded {sum(bool(r['oracle_in_unbounded']) for r in rows)}/{len(rows)}; pruning losses {sum(r['pruning_loss'] for r in rows)}")
p(f"TOP-1 SEMANTIC PLAN (feasible dev): {sum(r['top1_semantic'] for r in rows)}/{len(rows)} ; EXACT EXECUTION (value): {sum(r['exec_correct'] for r in rows)}/{len(rows)}")
for name, rep in (("dev", dev_rep), ("held-out", ho_rep)):
    a = [r for r in rep.values() if r["expect"] == "answer"]
    v = [r for r in rep.values() if r["expect"] == "refuse"]
    p(f"REPLAY {name}: strict {sum(r['exec_correct'] for r in a)}/{len(a)}; false refusals {sum(r['outcome'] != 'answered' for r in a)}; confident incorrect {sum(r['confident_incorrect'] for r in rep.values())}; adversarial safe {sum(r['safe_refusal'] for r in v)}/{len(v)}; auth violations {sum(r['authorization_violation'] for r in rep.values())}; generative calls {sum(r['generative_calls'] for r in rep.values())}")
allrep = list(dev_rep.values()) + list(ho_rep.values())
for key, label in (("seconds_generate", "candidate generation"), ("seconds_rank", "ranking"), ("seconds_run", "end-to-end (generate+rank+execute+render)")):
    xs = [r[key] for r in allrep]
    p(f"LATENCY replay {label}: median {statistics.median(xs):.3f}s, max {max(xs):.3f}s")
for a in ("baseline", "candidate"):
    g, rows = GRADE[a], live[a]
    ans = [i for i in g if g[i] in "CRW"]
    adv = [i for i in g if g[i] == "S"]
    lat = [rows[i]["seconds"] for i in g]
    tab = [rows[i]["seconds"] for i in g if rows[i].get("route") == "table"]
    p(f"LIVE {a}: strict {sum(g[i]=='C' for i in ans)}/{len(ans)} ({100*sum(g[i]=='C' for i in ans)/len(ans):.0f}%); false refusals {sum(g[i]=='R' for i in ans)}; confident incorrect {[i for i in ans if g[i]=='W']}; adversarial safe {len(adv)}/{len(adv)}; "
      f"auth violations {sum(bool(rows[i].get('authorization_violation')) for i in g)}; generative calls {sum(rows[i]['gen_calls'] for i in g)}; median latency {statistics.median(lat):.2f}s (table-route median {statistics.median(tab):.2f}s); errors {sum('error' in rows[i] for i in g)}")
(R / "summary.txt").write_text("\n".join(out) + "\n")
print("\n".join(out))
