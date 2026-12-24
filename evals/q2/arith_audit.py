"""Q2 offline audit (no model, no library): how often does a recorded answer write a two-operand calculation whose stated result is
not the exact result?  "3,550 x 0.207 = 735.85" is such a case (exact 734.85).  Only `A op B = C` with plain numbers is read; the
audit says whether C equals the exact result to the decimals it is written with, and records which cases were graded how.
  PY -I arith_audit.py CLOSURE_DIR OUT.json
"""
import json, re, sys
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from pathlib import Path

RUNS = ["regression43", "regression43_final2", "regression43_final3", "regression43_final4", "regression43_final5"]
NUM = r"-?\d[\d,]*(?:\.\d+)?"
EXPR = re.compile(rf"({NUM})\s*(?:[A-Za-z%£$€]+\s*)?([x\u00d7*/\u00f7+\-\u2212])\s*({NUM})\s*(?:[A-Za-z%£$€/ ]{{0,24}}?)\s*=\s*({NUM})")


def dec(s):
    try:
        return Decimal(s.replace(",", ""))
    except InvalidOperation:
        return None


def exact(a, op, b):
    if op in "x\u00d7*":
        return a * b
    if op in "/\u00f7":
        return a / b if b else None
    if op == "+":
        return a + b
    return a - b


def audit(answer: str):
    out = []
    for m in EXPR.finditer(answer.replace("**", "")):
        a, b, c = dec(m[1]), dec(m[3]), dec(m[4])
        if None in (a, b, c):
            continue
        r = exact(a, m[2], b)
        if r is None:
            continue
        places = len(m[4].split(".")[1]) if "." in m[4] else 0
        ok = r.quantize(Decimal(1).scaleb(-places), rounding=ROUND_HALF_UP) == c
        out.append({"expr": m[0][:80], "exact": format(r, "f")[:20], "stated": m[4], "correct": ok})
    return out


def find_answer(node):
    if isinstance(node, dict):
        for k in ("answer",):
            if isinstance(node.get(k), str) and node[k]:
                return node[k]
        for v in node.values():
            a = find_answer(v)
            if a:
                return a
    return None


def main():
    root = Path(sys.argv[1]); rows = []
    for run in RUNS:
        graded = {json.loads(l)["id"]: json.loads(l) for l in (root / run / "graded.jsonl").read_text().splitlines() if l.strip()}
        for p in sorted((root / run / "raw").glob("*.json")):
            d = json.loads(p.read_text()); cid = d["meta"]["id"]
            ans = find_answer(d.get("out") or {}) or ""
            for hit in audit(ans):
                rows.append({"run": run, "id": cid, "grade": graded.get(cid, {}).get("final"), **hit})
    Path(sys.argv[2]).write_text(json.dumps(rows, indent=1))
    wrong = [r for r in rows if not r["correct"]]
    print("expressions", len(rows), "stated-result-not-exact", len(wrong))
    for r in wrong:
        print(r["run"][-6:], r["id"], r["grade"], r["expr"], "exact", r["exact"], "stated", r["stated"])


main()
