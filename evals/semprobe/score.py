"""Offline (zero-call) scoring of recorded probe outputs, A2P program comparison, guard check of translated trees, and the
final case table.  PY -I score.py WORK RESULTS_DIR   (reads probe_live.jsonl, oracle_fresh.json, dir01/results/dir02 A2P)"""
import json, os, sys
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "dir01"))
os.environ["DIR01_CASES"] = "cases_fresh.json"
import run_experiment as R  # noqa: E402
import tree as T  # noqa: E402
import probe as P  # noqa: E402

work, res = sys.argv[1], Path(sys.argv[2])
rows = [json.loads(l) for l in open(res / "probe_live.jsonl")]
a2p = {r["id"]: r for r in map(json.loads, open(HERE.parent / "dir01/results/dir02/cases_fresh_A2P.jsonl"))}
oracle = {r["id"]: r for r in json.load(open(res / "oracle_fresh.json"))}
cases = {c["id"]: c for c in R.CASES}

REQ = {"cell": ["column"], "aggregate": ["fn", "rows"], "rows": [], "difference": ["left", "right"], "compare": ["left", "right"], "extreme_entity": ["fn", "rows", "entity_column", "measure"]}


def strict_valid(d):
    for n in d["nodes"]:
        need = list(REQ.get(n["type"], []))
        if n["type"] == "aggregate" and n.get("fn") != "count":
            need.append("column")
        if any(k not in n for k in need):
            return False, f"node {n['id']} ({n['type']}) lacks {[k for k in need if k not in n]}"
    return True, ""


def lenient(d):  # the one alias seen in the outputs: 'measure' used where an aggregate/cell needs 'column'
    d = json.loads(json.dumps(d))
    for n in d["nodes"]:
        if n["type"] in ("aggregate", "cell") and "column" not in n and "measure" in n:
            n["column"] = n.pop("measure")
    return d


def a2p_canon(sig):
    _w, op, body, *rest = sig
    flt = lambda fs: frozenset((c, o, tuple(sorted(v))) for c, o, v in fs)  # noqa: E731
    if op == "lookup":
        return ("cell", flt(body), rest[0][0])
    if op in ("sum", "average", "min", "max"):
        return (op, rest[0], flt(body))
    if op == "count":
        return ("count", flt(body))
    if op in ("difference", "compare"):
        return (op, *[("cell", flt(f), c) for f, c in body])
    raise T.Invalid(op)


from docket.intelligence.tables.question import check_plan  # noqa: E402
from docket.intelligence.tables.errors import Refusal  # noqa: E402
ctx, engine, allowed_all = R.env(work, 0.0)
recs_all, files = R.by_file(engine, allowed_all)
out = []
for r in rows:
    if r["arm"] != "tree":
        continue
    cid = r["id"]; c = cases[cid]; want, need = P.oracle_sem(cid)
    d = json.loads(r["raw"][r["raw"].find("{"): r["raw"].rfind("}") + 1])
    ok_s, why_s = strict_valid(d)
    entry = {"id": cid, "strict_valid": ok_s, "strict_problem": why_s}
    for tag, dd in (("strict", d), ("lenient", lenient(d))):
        try:
            got = T.canonical(dd); ok, why = T.equivalent(got, want, need_qualifier=need)
        except Exception as exc:  # noqa: BLE001
            ok, why = False, f"{type(exc).__name__}"
        entry[f"semantic_{tag}"] = bool(ok and (tag == "lenient" or ok_s)); entry[f"diff_{tag}"] = why
    # guard check: would the existing plan checks accept the translated program? (offline, zero calls)
    vid = files[c["doc"]]; recs = engine.records([vid]); table = recs[vid]["tables"][0]
    try:
        plan = P.to_plan(lenient(d), table["id"])
        if plan is None:
            entry["guard"] = "not translatable to the closed language"
        else:
            try:
                check_plan(plan, c["question"], recs[vid], table, wide_superlatives=False, context=[x for x in engine.table_context(vid, table, [vid])])
                entry["guard"] = "accepts"
            except Refusal as ref:
                entry["guard"] = f"refuses: {ref.code}"
    except Exception as exc:  # noqa: BLE001
        entry["guard"] = f"plan invalid: {type(exc).__name__}"
    out.append(entry)
json.dump(out, open(res / "tree_scored.json", "w"), indent=1)
# A2P program (best candidate, even when refused) vs the semantic oracle
a2p_rows = []
for cid in "f02 f03 f05 f08 f09 f10 f20 f22".split():
    r = a2p[cid]; want, need = P.oracle_sem(cid)
    if r["top5"]:
        try:
            ok, why = T.equivalent(a2p_canon(r["top5"][0]["sig"]), want, need_qualifier=need)
        except Exception as exc:  # noqa: BLE001
            ok, why = False, type(exc).__name__
    else:
        ok, why = False, "no candidate program"
    a2p_rows.append({"id": cid, "decision": r["outcome"] + "/" + r["status"], "value": r["computed_value"], "semantic_correct": ok, "diff": why})
json.dump(a2p_rows, open(res / "a2p_scored.json", "w"), indent=1)
for e in out: print(e)
for e in a2p_rows: print(e)
