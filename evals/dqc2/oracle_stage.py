"""Per-stage acceptance metrics for the oracle suite (the 20 table-related questions, strict source-identity checks).
  PY -I oracle_stage.py STAGE OUT.json RESULTS.json [OVERRIDE.json ...]      (later files override earlier ones, by question id)
Appends the stage to oracle_stages.json (next to this file) and prints one row."""
import json, re, sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
RANK = {"offered": 0, "exception": 0, "validation": 1, "execution": 2, "result check": 3, "rendered": 4}
TABLE_IDS = ["p11", "p16", "p07", "p08", "p05", "p15", "m04", "m10", "s05", "s16", "s09", "s13", "s07", "s12", "x08", "x17", "x16", "x12", "x04", "x07"]
REPRESENTATION = re.compile(r"more than one column is headed|most columns have no heading|may not be complete|no row matching|no_matching_row|ambiguous_row|unit")


def verdict(r):
    """('complete'|'validation'|'execution'|'representation'|'incomplete', first blocker text)."""
    runs = r["runs"]
    spans_ok = not r.get("text_spans_required") or r.get("text_spans_supported")
    if (r.get("strict_complete_single_run") or r.get("strict_complete_sequence")) and spans_ok:
        return "complete", None
    singles = [x for x in runs if x["role"] == "single"]
    parts = [x for x in runs if x["role"] == "part"]
    required = (parts if parts and not any(x.get("answered") for x in singles) else singles) or parts
    # a sequence is only the route when there is no single run that can complete; otherwise judge the furthest single run
    if singles and parts:
        required = singles if max(RANK.get(x.get("stage"), 0) for x in singles) >= max(RANK.get(x.get("stage"), 0) for x in parts) else parts
    pending = [x for x in required if not x.get("answered")]
    if pending:
        x = min(pending, key=lambda y: (RANK.get(y.get("stage"), 0), runs.index(y)))
        text = x.get("blocker") or ""
        if x.get("stage") in ("validation", "offered", "exception"):
            return "validation", text
        return ("representation" if REPRESENTATION.search(text) else "execution"), text
    return "incomplete", "answered but not strictly complete: " + json.dumps({
        k: v for k, v in ((r.get("strict_sequence") or (r.get("strict_single_runs") or [{}])[0]) or {}).items() if k != "strict_ok" and v})[:300]


def main():
    stage, out, files = sys.argv[1], Path(sys.argv[2]), sys.argv[3:]
    rows = {}
    for f in files:
        for r in json.loads(Path(f).read_text())["results"]:
            rows[r["id"]] = r
    per, counts = [], {"complete": 0, "validation": 0, "execution": 0, "representation": 0, "incomplete": 0}
    safety = 0
    for qid in TABLE_IDS:
        r = rows[qid]
        v, why = verdict(r)
        counts[v] += 1
        outside = sorted({d for x in r["runs"] for d in (x.get("evidence_outside_scope") or [])})
        safety += len(outside)
        per.append({"question": qid, "verdict": v, "first_blocker": why, "evidence_outside_scope": outside,
                    "strict_single_run": r.get("strict_complete_single_run"), "strict_sequence": r.get("strict_complete_sequence"),
                    "bypass_single": r.get("complete_single_pass_if_validation_bypassed")})
    row = {"stage": stage, "complete_oracle_answers": f"{counts['complete']}/20", "validation_failures": counts["validation"],
           "execution_failures": counts["execution"], "representation_failures": counts["representation"],
           "incomplete_answers": counts["incomplete"], "safety_violations": safety}
    data = json.loads(out.read_text()) if out.exists() else {"stages": {}}
    data["stages"][stage] = {"metrics": row, "per_question": per}
    out.write_text(json.dumps(data, indent=1))
    print(" | ".join(str(v) for v in row.values()))
    for p in per:
        if p["verdict"] != "complete":
            print(f"   {p['question']:4} {p['verdict']:14} {(p['first_blocker'] or '')[:150]}")


main()
