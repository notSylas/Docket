"""Candidate and default totals for both development sets, assembled from the saved runs (no model call)."""
import json, pathlib, sys
ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.append(str(ROOT / "tools"))
from docket_parity import graded
R = ROOT / "results"
load = lambda n: json.loads((R / n).read_text())


def outcome(case, res):
    if res.get("abstained"):
        return "right refusal" if not case["answerable"] else "false refusal"
    return "right" if case["answerable"] and graded(case, res) else "WRONG or partial"


def tally(name, cases, results):
    groups = {}
    for i, c in cases.items():
        groups.setdefault(outcome(c, results[i]) if i in results else "MISSING", []).append(i)
    ok = len(groups.get("right", [])) + len(groups.get("right refusal", []))
    print(f"{name}: {ok}/{len(cases)}", {g: len(v) for g, v in groups.items()})
    print("   wrong or partial:", groups.get("WRONG or partial", []))


first = {c["id"]: c for c in json.loads((ROOT / "data/parity/cases.json").read_text())}
new = {c["id"]: c for c in json.loads((ROOT / "evalset/cases.json").read_text())}

# first set, candidate: former failures (saved plans replayed on the final code), the daemon run, the text answers
cand = dict(load("table_replay_captured_PERIOD_BINDING+COMBINE_C.json"))
cand = {i: r for i, r in cand.items() if r.get("refusal") != "fell back to text"}
cand.update({i: r for i, r in load("sprint_text.json").items()})
cand.update({r["id"]: {"answer": r["answer"] or "", "abstained": r["abstained"], "full": r["pass"]} for r in load("planner_final.json")})
base = {r["id"]: {"answer": r["answer"] or "", "abstained": r["abstained"], "full": r["pass"]} for r in load("planner_defaults.json")}
for name, res in (("first set, defaults (one run)", base), ("first set, candidate (assembled)", cand)):
    groups = {}
    for i, c in first.items():
        r = res[i]  # daemon rows keep their own grade: their saved answers are cut at 300 characters
        g = ("right" if r["full"] else "false refusal" if r["abstained"] else "WRONG or partial") if "full" in r else outcome(c, r)
        groups.setdefault(g, []).append(i)
    print(f"{name}: {len(groups.get('right', []))}/{len(first)}", {g: len(v) for g, v in groups.items()}, groups.get("WRONG or partial", []))


def evalset(table_run, replay, text_run):
    out = {i: r for i, r in load(replay).items() if r.get("refusal") != "fell back to text"} if replay else {
        i: r for i, r in load(table_run).items() if not r.get("stopped")}
    for i, r in load(text_run).items():
        out.setdefault(i, r)
    return out


tally("new set, defaults", new, evalset("evalset_defaults.json", None, "evalset_text.json"))
tally("new set, candidate first score (before any change for this set)", new, evalset("evalset_C_firstscore.json", None, "evalset_text.json"))
guarded = dict(load("evalset_text.json"))
guarded["u20-payroll-wrong-year"] = {"answer": "", "abstained": True}  # verified by text_replay.py with the flag on
final = evalset("evalset_C.json", "table_replay_captured_PERIOD_BINDING+COMBINE_evalset.json", "evalset_text.json")
final["u20-payroll-wrong-year"] = guarded["u20-payroll-wrong-year"]
tally("new set, candidate after changes (tuned on this set)", new, final)
