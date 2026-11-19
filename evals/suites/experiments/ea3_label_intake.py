"""Validate a returned human-label sheet (pilot of 20 or the full 80) and report completion status.

  python ea3_label_intake.py --sheet <returned pilot_sheet.csv> --original ~/docket-ea2/human-pilot/pilot_sheet.csv

Read-only: it never writes labels, never fills a blank, and never converts anything into a label. It checks that the
reviewer changed only judgment columns, that values are in the allowed vocabulary, and prints how many cases are
complete, blank, low-confidence or invalid. Until `complete` equals the case count, the pilot is NOT human validation.
"""
from __future__ import annotations

import argparse
import csv
import sys
from collections import Counter

ALLOWED = {
    "correct": {"yes", "no", "true", "false", "1", "0", "y", "n", ""},
    "answerable_check": {"yes", "no", "unsure"},
    "citation_support": {"all_supported", "partly", "none", "no_citations"},
    "contradiction": {"none", "answer_vs_passage", "between_passages", "unsure"},
    "abstention": {"n/a", "appropriate", "wrongful", "should_have_declined"},
    "confidence": {"high", "medium", "low"},
}
FREE = {"supporting_evidence_ids", "missing_facts", "unsupported_claims", "notes"}
JUDGMENT = {*ALLOWED, *FREE}


def read(p):
    return list(csv.DictReader(open(p, newline="")))


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--sheet", required=True)
    ap.add_argument("--original", required=True)
    a = ap.parse_args()
    got, orig = read(a.sheet), read(a.original)
    status = Counter()
    errs: list[str] = []
    if [r["item_id"] for r in got] != [r["item_id"] for r in orig]:
        sys.exit("item ids or order differ from the original packet; refusing")
    fixed = [c for c in orig[0] if c not in JUDGMENT]   # works for the 20-case pilot sheet and the 80-item sheet
    allowed = {f: ok for f, ok in ALLOWED.items() if f in orig[0]}
    free = [f for f in FREE if f in orig[0]]
    for g, o in zip(got, orig):
        for f in fixed:
            if g.get(f) != o.get(f):
                errs.append(f"{g['item_id']}: fixed column '{f}' was edited")
        bad = [f"{f}={g[f]!r}" for f, ok in allowed.items() if g[f].strip() and g[f].strip().lower() not in ok]
        if bad:
            errs.append(f"{g['item_id']}: invalid values {bad}")
            status["invalid"] += 1
            continue
        filled = [f for f in (*allowed, *free) if g[f].strip()]
        if not filled:
            status["blank"] += 1
        elif not g["correct"].strip() or (("confidence" in g) and not g["confidence"].strip()):
            status["partial (missing correct or confidence)"] += 1
        elif g.get("confidence", "").strip().lower() == "low":
            status["complete but low confidence (reported separately)"] += 1
        else:
            status["complete"] += 1
    print(f"cases: {len(got)}  | " + ", ".join(f"{k}: {v}" for k, v in sorted(status.items())))
    for e in errs:
        print("ERROR:", e)
    done = status["complete"] + status["complete but low confidence (reported separately)"]
    print(f"human-labelled: {done}/{len(got)}" + ("" if done == len(got) else "  (NOT complete; not human validation)"))


if __name__ == "__main__":
    main()
