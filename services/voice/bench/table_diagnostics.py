"""One record per failed development question, built from the saved traces (no model call). Writes results/table_diagnostics.json."""
import json, pathlib

ROOT = pathlib.Path(__file__).resolve().parents[1]
load = lambda n: json.loads((ROOT / "results" / n).read_text())
MONTH = "total-jun24 blank-masala-apr25 mom-aug25 mom-sep25-negative ontime-aug budget-chai-jun diff-aug-jul actual-vs-budget-aug scope-fy2425-aug-total scope-budget-aug-total amb-aug-revenue amb-jun-total amb-chai-sep".split()
CAUSE = {**{k: ("incorrect validation rejection", "month abbreviation not accepted for the month named") for k in MONTH},
         **{k: ("incorrect validation rejection", "period total row not word for word in the question") for k in "h1-total-trap amb-q1-revenue multi-q2-rev-wb-deck".split()},
         "zero-masala-may25": ("incorrect validation rejection", "year not matched to the fiscal year"),
         **{k: ("invalid neural plan", "sum or average with left/right fields") for k in "rusk-q2 avg-q1-total total-spend-sep avg-chai-fy24".split()},
         **{k: ("unsupported composition or operation", "planner answered none") for k in "pct-aug-sep multi-opex-memo-wb".split()},
         "growth-q2-yoy": ("unresolved", "never reached the table path; text answer was 'I don't know'"),
         "fu-other-year": ("execution path", "history present, so the table path is skipped"),
         "fu-actual-vs-budget": ("execution path", "history present, so the table path is skipped")}
SECONDARY = {"actual-vs-budget-aug": "needs two tables", "total-spend-sep": "needs two tables", "multi-q2-rev-wb-deck": "needs table plus deck text",
             "multi-opex-memo-wb": "needs table plus memo text", **{k: "no year named: needs every year's figure" for k in "amb-aug-revenue amb-jun-total amb-chai-sep amb-q1-revenue".split()}}
traces, base = load("table_trace_A.json"), {r["id"]: r for r in load("planner_defaults.json")}
cases = {c["id"]: c for c in json.loads((ROOT / "data/parity/cases.json").read_text())}
out = []
for qid, t in traces.items():
    short = qid.split("-", 1)[1].removeprefix("num-").removeprefix("der-")
    short = next(k for k in CAUSE if qid.endswith(k))
    out.append({"id": qid, "question": t["question"], "expected": cases[qid]["must_contain"], "documents": cases[qid]["source_documents"],
                "history": t["history"], "tables_offered": t["offered"], "raw_plan": next((c["raw"] for c in t["calls"] if c["kind"] == "planner"), None),
                "parsed_plan": (t.get("table_query") or {}).get("plan"), "rejection": (t["refusals"] or [None])[-1],
                "final_response": base[qid]["answer"], "seconds": base[qid]["s"], "first_cause": CAUSE[short][0], "detail": CAUSE[short][1],
                "also": SECONDARY.get(short)})
assert len(out) == 26
(ROOT / "results/table_diagnostics.json").write_text(json.dumps(out, indent=1))
from collections import Counter
print(Counter((r["first_cause"], r["detail"]) for r in out))
