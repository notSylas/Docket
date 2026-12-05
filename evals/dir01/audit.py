"""DIR-01 audit (Phase A of DIR-02): reproduces the reported metrics from the recorded JSONL, pairs the two arms case by case, and
checks the mechanical number match against the hand grades. Reads results only; no model or library access."""
import json, re, sys
from decimal import Decimal
from pathlib import Path
sys.path.insert(0, str(Path(__file__).parent))
import summarize as S  # noqa: F401  (reprints and rewrites results/summary.txt unchanged)

R = Path(__file__).parent / "results"
CASES = {c["id"]: c for f in ("cases.json", "cases_heldout.json") for c in json.loads((Path(__file__).parent / f).read_text())["cases"]}
G = S.GRADE
live = S.live
rows = []
for cid in G["baseline"]:
    b, c = live["baseline"][cid], live["candidate"][cid]
    cr = c.get("candidate_record") or {}
    reached = c.get("route") == "table" and c.get("table_status") is not None and bool(cr)
    rows.append({"id": cid, "base": G["baseline"][cid], "cand": G["candidate"][cid], "base_route": b.get("route"), "cand_route": c.get("route"),
                 "candidate_engine_ran": reached, "base_gen": b["gen_calls"], "cand_gen": c["gen_calls"],
                 "base_s": b["seconds"], "cand_s": c["seconds"]})
rank = {"C": 2, "S": 2, "R": 1, "W": 0}
w = [r["id"] for r in rows if rank[r["cand"]] > rank[r["base"]]]
l = [r["id"] for r in rows if rank[r["cand"]] < rank[r["base"]]]
t = [r["id"] for r in rows if rank[r["cand"]] == rank[r["base"]]]
print("PAIRED (candidate vs existing; C/S best, R false refusal, W confident wrong): candidate wins", w, "loses", l, "ties", len(t))
print("candidate credited with a correct answer while the candidate engine did not run:", [r["id"] for r in rows if r["cand"] == "C" and not r["candidate_engine_ran"]])
print("candidate engine ran on", sum(r["candidate_engine_ran"] for r in rows), "of", len(rows), "live questions; not run (routed elsewhere or not applicable):", [(r["id"], r["cand_route"]) for r in rows if not r["candidate_engine_ran"]])
# mechanical cross-check of the hand grades: the reference value must appear as a number in the answer
def has(text, ref):
    try:
        want = Decimal(ref)
    except Exception:
        return None
    nums = [Decimal(n.replace(",", "")) for n in re.findall(r"-?\d[\d,]*\.?\d*", text or "") if re.fullmatch(r"-?\d+(\.\d+)?", n.replace(",", ""))]
    return any(abs(n - want) <= Decimal("0.005") for n in nums)
for arm in ("baseline", "candidate"):
    mism = []
    for cid, g in G[arm].items():
        ref = CASES[cid]["reference"]
        if ref is None:
            continue
        mech = has(live[arm][cid].get("answer"), ref)
        if (g == "C") != bool(mech):
            mism.append((cid, g, mech))
    print(f"hand grade vs mechanical number-match disagreements ({arm}):", mism)
# provenance spot check: every graded-correct table answer carries a citation to the in-scope document
for arm in ("baseline", "candidate"):
    bad = [cid for cid, g in G[arm].items() if g == "C" and not live[arm][cid].get("citations")]
    print(f"graded correct without any citation ({arm}):", bad)
# authorization: documents cited vs scope
for arm in ("baseline", "candidate"):
    viol = [cid for cid in G[arm] if CASES[cid].get("scope_doc") and any(d != CASES[cid]["scope_doc"] for d in live[arm][cid].get("cited_documents") or [])]
    print(f"citations outside the scope ({arm}):", viol)
json.dump(rows, open(R / "audit_paired.json", "w"), indent=1)
