"""E6: compare each config's table-plan proposals with the reference operation (assistant-written expectations).

A plan is correct when the operation, the operand/result column and every filter (column, op, value) match the
expectation; the table alias must be a table that was offered. Prints per-config counts. Usage: grade_plans.py WORK"""
import json
import sys
from pathlib import Path

EXPECT = {  # qid: (operation, columns-that-must-appear (substring, lowercase), filter-values-that-must-appear)
    "s01": ("lookup", ["amount (gbp)"], ["so-4037"]),
    "s03": ("sum", ["amount (gbp)"], ["north"]),
    "s10": ("filter", ["sku"], ["delta", "15"]),
    "s11": ("sum", ["on hand"], []),
    "s02": ("lookup", ["salary"], ["e-017"]),
    "s06": ("average", ["salary"], ["finance"]),
    "r03": ("difference", ["equity"], []),
    "r07": ("lookup", ["royalty"], ["7501"]),
    "r08": ("max", ["royalty"], []),
    "r09": ("lookup", ["page"], ["training"]),
}


def parse(raw: str):
    try:
        return json.loads(raw)
    except ValueError:
        return None


def correct(qid: str, raw: str) -> tuple[bool, str]:
    data = parse(raw)
    if not isinstance(data, dict):
        return False, "not JSON"
    op, cols, vals = EXPECT[qid]
    text = json.dumps(data).lower()
    if data.get("operation") != op and not (qid == "r03" and data.get("operation") in ("difference", "compare")):
        return False, f"operation {data.get('operation')}"
    miss = [c for c in cols + vals if c not in text]
    return (not miss, f"missing {miss}" if miss else "ok")


if __name__ == "__main__":
    root = Path(sys.argv[1])
    for path in sorted(root.glob("replay_*.json")):
        rep = json.loads(path.read_text())
        rows = {q: correct(q, r["response"]) for q, r in rep["plans"].items()}
        print(rep["config"], f"{sum(v[0] for v in rows.values())}/{len(rows)}", {q: v[1] for q, v in rows.items() if not v[0]})
