"""R3: replay every recorded single-turn answered (non-abstained, complete or partial) answer of both development runs through the current audit."""
import sys, json, os, glob
sys.path.insert(0, os.path.dirname(__file__))
import r3_replay as r
rows = []
for run in ("cand", "frozen"):
    G = {json.loads(l)["id"]: json.loads(l) for l in open(r.RUNS[run] + "graded.jsonl")}
    for p in sorted(glob.glob(r.RUNS[run] + "raw/*.json")):
        i = os.path.basename(p)[:-5]
        o = json.load(open(p))["out"]
        resp = o.get("response") or {}
        if o.get("kind") != "ask" or i not in r.Q or resp.get("abstained") or resp.get("answer_outcome") not in ("complete", "partial"):
            continue
        try:
            j = r.judge(run, i)
        except Exception as e:  # noqa: BLE001
            print("ERR", run, i, e); continue
        g = G.get(i, {})
        rows.append({"run": run, **j, "grade": g.get("grade"), "value_correct": g.get("value_correct"), "confident_wrong": g.get("confident_wrong")})
json.dump(rows, open(os.path.join(os.path.dirname(__file__), "r3_replay_all.json"), "w"), indent=1)
for run in ("cand", "frozen"):
    rs = [x for x in rows if x["run"] == run]
    up = [x for x in rs if x["recorded_outcome"] == "partial" and x["now_outcome"] == "complete"]
    down = [x for x in rs if x["recorded_outcome"] == "complete" and x["now_outcome"] != "complete"]
    print(run, "answered", len(rs), "partial->complete", len(up), [(x["id"], x["grade"], x["value_correct"]) for x in up])
    print(run, "complete->not complete", len(down), [(x["id"], x["grade"], x["value_correct"], x["confident_wrong"], x["now_violations"]) for x in down])
    print(run, "still partial:", [(x["id"], x["value_correct"], x["now_violations"], x["completeness"]) for x in rs if x["now_outcome"] != "complete" and x["recorded_outcome"] == "partial"])
    print(run, "complete now with value wrong:", [(x["id"], x["grade"]) for x in rs if x["now_outcome"] == "complete" and x["value_correct"] is False])
