"""Planner integration: the unchanged Qwen3:14b table planner and plan language, existing representation (R0 view) versus the
H1 representation (R3 view: section-evidence library + repeated-label exposure + unit provenance + one-word heading grounding).

  PY -I h1_planner.py replay WORK OUT.jsonl LIB_TAG          # zero calls: the RECORDED planner output (probe_live.jsonl) is
                                                            # fed through the full TableQuery pipeline on this library
  PY -I h1_planner.py live   WORK OUT.jsonl LIB_TAG --cases f02,... [--only R3view|R0view|both]
Hard budget 16 generative calls for this assignment (results/budget_h1.json). The model never sees oracle, reference or any
earlier output. Same settings as the earlier probe (think off, T 0, num_predict from Settings, JSON-schema output)."""
import argparse, json, os, sys, time
from decimal import Decimal
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "dir01"))
os.environ["DIR01_CASES"] = "cases_fresh.json"
import run_experiment as R  # noqa: E402
import tree as T  # noqa: E402
import probe as P  # noqa: E402
from docket.intelligence.tables.engine import TableEngine  # noqa: E402
from docket.intelligence.tables.query import TableQuery  # noqa: E402

BUDGET = HERE / "results" / "budget_h1.json"
CAP = 16
SEM = {**P.SEM, "f06": ({"operation": "lookup", "columns": ["FY2022"], "filters": [{"column": "Line item", "op": "eq", "value": "Revenue / Other"}]}, {"revenue"})}


def used():
    return json.loads(BUDGET.read_text())["calls"] if BUDGET.exists() else 0


class Gate:
    def __init__(self, inner=None, canned=None):
        self.inner, self.canned = inner, canned

    def generate(self, *, system, prompt, **opts):
        if self.canned is not None:
            return self.canned
        n = used()
        if n >= CAP:
            raise RuntimeError("generative-call budget exhausted")
        BUDGET.write_text(json.dumps({"calls": n + 1, "cap": CAP}))
        return self.inner.generate(system=system, prompt=prompt, **opts)


def main():
    ap = argparse.ArgumentParser(); ap.add_argument("mode"); ap.add_argument("work"); ap.add_argument("out"); ap.add_argument("tag")
    ap.add_argument("--cases", default="f02,f03,f05,f08,f09,f10,f20,f22"); ap.add_argument("--only", default="both")
    a = ap.parse_args()
    import harness, common
    common.setup(a.work)
    ctx, _c = harness.make_context()
    _, base, allowed_all = R.env(a.work, 0.0)
    recs_all, files = R.by_file(base, allowed_all)
    cases = {c["id"]: c for c in R.CASES}
    recorded = {}
    for l in open(HERE / "results" / "probe_live.jsonl"):
        r = json.loads(l)
        if r["arm"] == "planner":
            recorded[r["id"]] = r["raw"]
    arms = {"R0view": dict(units=False, expose=False, single=False), "R3view": dict(units=True, expose=True, single=True)}
    s = ctx.settings
    for cid in a.cases.split(","):
        c = cases[cid]; vid = files[c["doc"]]
        for arm, cfg in arms.items():
            if a.mode == "replay" and arm != a.tag:
                continue
            if a.mode == "live" and a.only != "both" and a.only != arm:
                continue
            engine = TableEngine(base._session_factory, base._store, max_pages=base._max_pages, row_context=True, unit_provenance=cfg["units"])
            gate = Gate(canned=recorded[cid]) if a.mode == "replay" else Gate(inner=ctx.gateway)
            tq = TableQuery(engine, gate, model=s.table_query_model, num_predict=s.table_query_num_predict, max_tables=s.table_query_max_tables,
                            expose_repeats=cfg["expose"], single_word_heading=cfg["single"])
            want, need = P.oracle_sem(cid) if cid not in SEM else (T.from_plan(SEM[cid][0]), SEM[cid][1])
            t0 = time.perf_counter()
            before = used()
            out = tq.run(c["question"], [vid], [], [vid])
            rec = out.record or {}
            raw = rec.get("plan_raw", "")
            row = {"id": cid, "mode": a.mode, "arm": arm, "lib": a.tag, "raw": raw[:700], "status": out.status, "refusal": (rec.get("refusal") or {}).get("code"),
                   "answer": (out.answer or "")[:260], "calls": used() - before, "seconds": round(time.perf_counter() - t0, 2)}
            try:
                d = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
                ok, why = T.equivalent(T.from_plan(d), want, need_qualifier=need)
                row.update(program_valid=True, semantic_correct=ok, semantic_diff=why)
            except Exception as exc:  # noqa: BLE001
                row.update(program_valid=False, semantic_correct=False, semantic_diff=f"{type(exc).__name__}"[:80])
            v = P.val_of(rec) if out.status == "answered" else None
            ref = P.CORRECTED.get(cid, c["reference"])
            row["value"] = v
            row["answer_correct"] = bool(v is not None and abs(Decimal(str(v).replace(",", "")) - Decimal(ref)) <= Decimal("0.005"))
            ops = rec.get("operands") or []
            row["provenance_ok"] = bool(ops) and all(o.get("chunk_ids") and o.get("row_id") for o in ops) and bool((rec.get("table") or {}).get("content_hash")) if out.status == "answered" else None
            row["unit"] = rec.get("unit") if out.status == "answered" else None
            row["unit_source"] = next(((o["unit_info"]["sources"][0]["text"], o["unit_info"]["sources"][0]["scope"]) for o in ops if (o.get("unit_info") or {}).get("sources")), None)
            R.write(a.out, row)
            print(cid, arm, "sem", row["semantic_correct"], row.get("semantic_diff"), "|", out.status, row["refusal"], "| ans ok", row["answer_correct"], "| unit", row["unit"], "| calls", row["calls"])


main()
