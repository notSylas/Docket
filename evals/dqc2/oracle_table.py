"""Merge oracle_replay outputs and build the one-row-per-question ceiling table.
  PY -I oracle_table.py MAIN.json S07.json OUT.json"""
import json, re, sys
from pathlib import Path

RANK = {"offered": 0, "exception": 0, "validation": 1, "execution": 2, "result check": 3, "rendered": 4}

DEFECTS = [  # (id, label, pattern over the blocker text)
    ("D0", "a required fact is prose only (not in any table)", r"^PROSE$"),
    ("D1", "filter value must appear in the question's own words (implied row, alias, footnoted or path label)", r"filter value .* is not in the question"),
    ("D2", "year/period in the question must be a plan filter (title, file name or heading carries it)", r"mentions the period"),
    ("D3", "section/line hierarchy not bound (parent row has no values, sheet indent or sub-heading not kept as row context)", r"no_matching_row|ambiguous_row|no row matching"),
    ("D4", "table representation: duplicate/lost headings or table split across pages", r"more than one column is headed|most columns have no heading|may not be complete"),
    ("D5", "operation set: no row-wise sum, no argmax/tie across columns, single-figure parts only", r"calculation that is not supported|highest or lowest|asks for a difference|does not ask for a"),
    ("D6", "unit alignment: table-level unit note overrides a column's own stated unit", r"UNIT"),
]


def defect_of(text: str | None, qid: str = "") -> str:
    if text and text.startswith("answer lacks facts"):
        return "D0" if qid in ("m04", "m10") else "D5"
    for did, _label, pat in DEFECTS:
        if text and re.search(pat, text):
            return did
    return "-" if not text else "?"


def best_run(row):
    runs = row["runs"]
    if not runs:
        return None
    def key(r):
        b = r.get("with_validation_bypassed") or {}
        return (RANK.get(r.get("stage"), 0), len(r.get("facts_present") or []), RANK.get(b.get("stage"), 0), len(b.get("facts_present") or []))
    return max(runs, key=key)


def main():
    main_data = json.loads(Path(sys.argv[1]).read_text())
    s07 = json.loads(Path(sys.argv[2]).read_text())["results"][0]
    rows = [s07 if r["id"] == "s07" else r for r in main_data["results"]]
    table = []
    for r in rows:
        best = best_run(r)
        runs = r["runs"]
        reached_exec = any(RANK.get(x.get("stage"), 0) >= 2 for x in runs)
        rendered = any(x.get("answered") for x in runs)
        holds = [v for x in runs for v in (x.get("cells_hold_figures") or {}).values()]
        if not runs:
            evidence = "text passage only (no table plan)"
        else:
            evidence = "yes" if holds and all(holds) else ("partial" if any(holds) else "no (figures not in stored cells)")
            if r["id"] in ("m04", "m10"):
                evidence = "partial (some facts are prose only)"
        validation = "n/a" if not runs else ("yes" if reached_exec else "no")
        execution = "n/a" if not runs else ("yes" if rendered else ("no" if reached_exec else "not reached"))
        bp = (best or {}).get("with_validation_bypassed")
        if bp and not rendered:
            execution += f" (validation bypassed: {'yes' if bp.get('answered') else 'no'})"
        if not runs:
            complete = "n/a (text path)"
            live = r["diagnostic_live"]["correct"]
        elif r["complete_single_pass"]:
            complete = "yes"
        elif r["complete_by_sequence"]:
            complete = "only as a sequence of runs"
        else:
            complete = "no"
        if runs and complete == "no" or complete.startswith("only"):
            alt = "yes" if r["complete_single_pass_if_validation_bypassed"] else ("sequence" if r["complete_by_sequence_if_validation_bypassed"] else "no")
            complete += f" (if validation bypassed: {alt})"
        blocker = None
        if best:
            blocker = best.get("blocker")
            if not blocker and best.get("facts_missing"):
                blocker = f"answer lacks facts {best['facts_missing']}"
        after = None
        if bp and not bp.get("answered"):
            after = bp.get("blocker")
        elif bp and bp.get("facts_missing"):
            after = f"answer lacks facts {bp['facts_missing']}"
        if r["id"] == "x12":
            after = "unit alignment: SOI 'Average (dollars)' column carries the sheet's 'thousands' unit, so ratio downgraded to report"
        row = {
            "question": r["id"], "category": r["category"],
            "reference_verified": r["reference_check"]["verified"],
            "evidence_available": evidence, "plan_expressible": r["expressible"],
            "validation_passes": validation, "execution_succeeds": execution, "complete_answer": complete,
            "first_blocker": blocker or ("none" if complete == "yes" else "n/a"),
            "first_blocker_defect": defect_of(blocker, r["id"]),
            "next_blocker_after_validation_bypassed": after,
            "next_defect": "D6" if r["id"] == "x12" else defect_of(after, r["id"]),
            "diagnostic_live_correct": r["diagnostic_live"]["correct"],
            "expressible_note": r["expressible_note"],
        }
        table.append(row)
    summary = {
        "executed_diagnostic_questions": len(table),
        "reference_verified": sum(t["reference_verified"] for t in table),
        "complete_single_pass_through_pipeline": [t["question"] for t in table if t["complete_answer"] == "yes"],
        "complete_only_as_sequence": [t["question"] for t in table if t["complete_answer"].startswith("only")],
        "text_path_questions": [t["question"] for t in table if t["complete_answer"].startswith("n/a")],
        "defect_counts_first_blocker": {},
        "defect_counts_after_bypass": {},
    }
    for t in table:
        if t["first_blocker_defect"] not in ("-",):
            summary["defect_counts_first_blocker"].setdefault(t["first_blocker_defect"], []).append(t["question"])
        if t["next_defect"] not in ("-", None):
            summary["defect_counts_after_bypass"].setdefault(t["next_defect"], []).append(t["question"])
    out = {"harness": "oracle_replay.py + oracle_table.py", "model_calls": 0, "flags": main_data["flags"],
           "defects": {d: l for d, l, _ in DEFECTS}, "summary": summary, "table": table, "detail": rows}
    Path(sys.argv[3]).write_text(json.dumps(out, indent=1, default=str))
    print("| Question | Reference verified | Evidence available | Plan expressible | Validation passes | Execution succeeds | Complete answer | First blocker |")
    print("|---|---|---|---|---|---|---|---|")
    for t in table:
        print(f"| {t['question']} | {'yes' if t['reference_verified'] else 'NO'} | {t['evidence_available']} | {t['plan_expressible']} | {t['validation_passes']} | {t['execution_succeeds']} | {t['complete_answer']} | {t['first_blocker_defect']}: {(t['first_blocker'] or '')[:110]} |")
    print(json.dumps(summary, indent=1))


main()
