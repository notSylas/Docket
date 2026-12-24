"""Semantic probe: existing planner vs a single-call compositional program (expression DAG) on diagnostic cases.

  PY -I probe.py dry  WORK OUT.jsonl            # zero model calls: a scripted stub proves parsing, canonical form, translation
  PY -I probe.py run  WORK OUT.jsonl [--arms planner,tree] [--ids f02,...]
Hard budget: 16 generative calls in total across all runs (results/budget.json). No retries. The model never sees the oracle,
the reference or any A2P output. Evidence shown is exactly what the existing planner is shown (`describe`), for the one table of
the scoped document, read through `TableEngine.records(allowed)` (authorization first)."""
import argparse, json, os, sys, time
from decimal import Decimal
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "dir01"))
os.environ["DIR01_CASES"] = "cases_fresh.json"
import run_experiment as R  # noqa: E402
import tree as T  # noqa: E402
from oracle import ORACLE  # noqa: E402  (module-level main guarded below)

BUDGET = HERE / "results" / "budget.json"
CAP = 16
CORRECTED = {"f22": "312801"}
# semantic oracle overrides: the SOURCE-STATED meaning of the question where the stored row name lacks the section
SEM = {
    "f05": ({"operation": "lookup", "columns": ["FY2023"], "filters": [{"column": "Line item", "op": "eq", "value": "Expenditure / Grants"}]}, {"expenditure"}),
    "f22": ({"operation": "difference",
             "left": {"column": "Generation at Utility Scale Facilities / Coal", "filters": [{"column": "Period", "op": "eq", "value": "Annual Totals / 2019"}]},
             "right": {"column": "Generation at Utility Scale Facilities / Coal", "filters": [{"column": "Period", "op": "eq", "value": "Annual Totals / 2024"}]}}, {"annual totals"}),
}


def oracle_sem(cid):
    plan, need = SEM.get(cid, (ORACLE[cid][1], set()))
    plan = json.loads(json.dumps(plan))
    return T.from_plan(plan), need


def used():
    return json.loads(BUDGET.read_text())["calls"] if BUDGET.exists() else 0


class Budgeted:
    def __init__(self, inner, stub=False):
        self.inner, self.stub, self.log = inner, stub, []

    def generate(self, *, system, prompt, **opts):
        if not self.stub:
            n = used()
            if n >= CAP:
                raise RuntimeError("generative-call budget exhausted")
            BUDGET.parent.mkdir(exist_ok=True); BUDGET.write_text(json.dumps({"calls": n + 1, "cap": CAP}))
        t0 = time.perf_counter()
        out = self.inner.generate(system=system, prompt=prompt, **opts)
        self.log.append({"seconds": round(time.perf_counter() - t0, 2), "chars": len(out or "")})
        return out


class Stub:
    def __init__(self, texts): self.texts = list(texts)
    def generate(self, *, system, prompt, **opts): return self.texts.pop(0)


def to_plan(tree_d, table_id):
    """Translate the answer node to the closed plan language when it has an equivalent (None otherwise)."""
    from docket.intelligence.tables.plan import parse_plan
    nodes = {n["id"]: n for n in tree_d["nodes"]}
    a = nodes[tree_d["answer"]]
    t = a["type"]
    fl = lambda n: [f for f in (n.get("filters") or [])]  # noqa: E731
    if t == "cell":
        d = {"operation": "lookup", "filters": fl(a), "columns": [a["column"]]}
    elif t == "aggregate":
        rows = nodes[a["rows"]]
        d = {"operation": "count", "filters": fl(rows)} if a["fn"] == "count" else {"operation": a["fn"], "column": a["column"], "filters": fl(rows)}
    elif t in ("difference", "compare"):
        l, r = nodes[a["left"]], nodes[a["right"]]
        if l["type"] != "cell" or r["type"] != "cell":
            return None
        d = {"operation": t, "left": {"filters": fl(l), "column": l["column"]}, "right": {"filters": fl(r), "column": r["column"]}}
    else:
        return None
    return parse_plan({**d, "table": table_id})


def val_of(rec):
    from run_experiment import _lookup_value
    return rec.get("result") if rec.get("result") is not None else _lookup_value(rec)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("mode"); ap.add_argument("work"); ap.add_argument("out")
    ap.add_argument("--arms", default="planner,tree"); ap.add_argument("--ids", default="f02,f03,f05,f08,f09,f10,f20,f22")
    a = ap.parse_args()
    from docket.intelligence.tables.query import TableQuery, describe
    from docket.intelligence.tables.errors import Refusal
    import harness, common
    common.setup(a.work)
    ctx, _counter = harness.make_context()
    _, engine, allowed_all = R.env(a.work, 0.0)
    recs_all, files = R.by_file(engine, allowed_all)
    cases = {c["id"]: c for c in R.CASES}
    gw = Budgeted(ctx.gateway) if a.mode == "run" else None
    s = ctx.settings
    for cid in a.ids.split(","):
        c = cases[cid]; vid = files[c["doc"]]
        allowed = [vid]; recs = engine.records(allowed)           # authorization before any content
        table = recs[vid]["tables"][0]; cand = [(vid, recs[vid], table)]
        ref = CORRECTED.get(cid, c["reference"])
        want, need = oracle_sem(cid)
        for arm in a.arms.split(","):
            row = {"id": cid, "arm": arm, "question": c["question"]}
            if a.mode == "dry":
                g = Budgeted(Stub([json.dumps(DRY[cid][arm])]), stub=True)
            else:
                g = gw
            tq = TableQuery(engine, g, model=s.table_query_model, num_predict=s.table_query_num_predict, max_tables=s.table_query_max_tables)
            t0 = time.perf_counter()
            if arm == "planner":
                out = tq.run(c["question"], allowed, [], [vid])
                rec = out.record or {}
                raw = rec.get("plan_raw", "")
                row.update(raw=raw[:900], status=out.status, refusal=(rec.get("refusal") or {}).get("code"), answer=(out.answer or "")[:160])
                try:
                    data = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
                    got = T.from_plan(data)
                    ok, why = T.equivalent(got, want, need_qualifier=need)
                    row.update(program_valid=True, semantic_correct=ok, semantic_diff=why)
                except Exception as exc:  # noqa: BLE001
                    row.update(program_valid=False, semantic_correct=False, semantic_diff=f"{type(exc).__name__}: {exc}"[:120])
                v = val_of(rec) if out.status == "answered" else None
                row.update(value=v)
            else:
                described = []
                text = describe("T1", recs[vid], table, c["question"])
                cap = [x for x in tq._context(vid, table, {vid}) if x.strip()][:3]
                if cap:
                    head, _, rest = text.partition("\n")
                    text = "\n".join([head, "  printed above the table: " + " | ".join(x[:200] for x in cap), rest])
                described.append(text)
                opts = {"options": {"temperature": 0.0, "num_predict": 700}, "think": False, "format": T.schema(1)}
                if s.table_query_model:
                    opts["model"] = s.table_query_model
                raw = g.generate(system=T.SYSTEM, prompt=T.prompt(c["question"], described), **opts) or ""
                row["raw"] = raw[:1800]
                try:
                    d = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
                    got = T.canonical(d)
                    ok, why = T.equivalent(got, want, need_qualifier=need)
                    row.update(program_valid=True, semantic_correct=ok, semantic_diff=why, unresolved=d.get("unresolved"), node_types=[n.get("type") for n in d["nodes"]])
                    try:
                        plan = to_plan(d, table["id"])
                        row["translatable"] = plan is not None
                        if plan is not None:
                            res = engine.execute(plan, allowed, records=recs)
                            v = res.value if res.value is not None else (res.operands[0].number or res.operands[0].original if len(res.operands) == 1 else None)
                            row.update(executes=True, value=None if v is None else str(v))
                    except Refusal as r:
                        row.update(executes=False, exec_refusal=r.to_record().get("code"), value=None)
                except Exception as exc:  # noqa: BLE001
                    row.update(program_valid=False, semantic_correct=False, semantic_diff=f"{type(exc).__name__}: {exc}"[:160])
            v = row.get("value")
            row["numeric_matches_reference"] = bool(v is not None and abs(Decimal(str(v).replace(",", "")) - Decimal(ref)) <= Decimal("0.005"))
            row["seconds"] = round(time.perf_counter() - t0, 2)
            row["calls_used_total"] = used()
            R.write(a.out, row)
            print(cid, arm, "valid", row.get("program_valid"), "SEM", row.get("semantic_correct"), row.get("semantic_diff"), "| num", row.get("numeric_matches_reference"), row.get("status") or row.get("executes"), "calls", row["calls_used_total"])


DRY = {  # scripted stub outputs for the dry run only (no model)
    cid: {"planner": {"operation": "none"}, "tree": {"nodes": [{"id": "n1", "type": "rows", "table": "T1", "filters": []}], "answer": "n1", "unresolved": []}}
    for cid in "f02 f03 f05 f08 f09 f10 f20 f22".split()
}
DRY["f02"]["tree"] = {"nodes": [{"id": "n1", "type": "rows", "table": "T1", "filters": [{"column": "ward", "op": "eq", "value": "Maternity"}]},
                                {"id": "n2", "type": "aggregate", "fn": "max", "rows": "n1", "column": "avg_stay_days"}], "answer": "n2", "unresolved": []}
DRY["f02"]["planner"] = {"operation": "max", "table": "T1", "column": "avg_stay_days", "filters": [{"column": "ward", "op": "eq", "value": "Maternity"}]}
DRY["f08"]["tree"] = {"nodes": [{"id": "n1", "type": "cell", "table": "T1", "filters": [{"column": "Line item", "op": "eq", "value": "Sales tax"}], "column": "FY2024"},
                                {"id": "n2", "type": "cell", "table": "T1", "filters": [{"column": "Line item", "op": "eq", "value": "Sales tax"}], "column": "FY2021"},
                                {"id": "n3", "type": "difference", "left": "n1", "right": "n2"}], "answer": "n3", "unresolved": []}

if __name__ == "__main__":
    main()
