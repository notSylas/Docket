"""H2-A controlled evaluation of the planner-to-engine contract over the 23-question fresh-v2 exposed set.

  PY -I h2a_eval.py replay WORK OUT.jsonl VARIANT --raws FILE.jsonl [--field raw] [--cases ...]   zero calls
  PY -I h2a_eval.py live   WORK OUT.jsonl VARIANT --cases f02,...                                  generative calls
  PY -I h2a_eval.py probe  WORK OUT.jsonl                                                           1 adversarial call

VARIANT (all use the production-equivalent recovery configuration: wide superlatives, unmatched-filter refusal, numeric
contract, row context; the earlier H1 harness left the first three at their library defaults):
  V0  H1 disabled, flat schema                     (library R0: the existing import)
  V1  H1 only                                      (library R3: section evidence on; units, repeated labels, one-word grounding)
  V2  V1 + typed planner schema (one branch per operation)
  V3  V2 + source-supported grounding rules + unit suffixes
Hard budget 16 generative calls (results/budget_h2a.json). The model never sees an oracle, reference or earlier output."""
import argparse, json, os, sys, time
from decimal import Decimal
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "dir01"))
os.environ["DIR01_CASES"] = "cases_fresh.json"
import run_experiment as R  # noqa: E402
import tree as T  # noqa: E402
import probe as P  # noqa: E402
import jsonschema  # noqa: E402
from docket.intelligence.tables.engine import TableEngine  # noqa: E402
from docket.intelligence.tables.plan_schema import plan_json_schema  # noqa: E402
from docket.intelligence.tables.query import TableQuery  # noqa: E402

BUDGET = HERE / "results" / "budget_h2a.json"
CAP = 16
SEM = {**P.SEM, "f06": ({"operation": "lookup", "columns": ["FY2022"], "filters": [{"column": "Line item", "op": "eq", "value": "Revenue / Other"}]}, {"revenue"})}
VARIANTS = {
    "V0": dict(units=False, expose=False, single=False, typed=False, ground=False, suffix=False),
    "V1": dict(units=True, expose=True, single=True, typed=False, ground=False, suffix=False),
    "V2": dict(units=True, expose=True, single=True, typed=True, ground=False, suffix=False),
    "V3": dict(units=True, expose=True, single=True, typed=True, ground=True, suffix=True),
}


def used():
    return json.loads(BUDGET.read_text())["calls"] if BUDGET.exists() else 0


class Gate:
    def __init__(self, inner=None, canned=None):
        self.inner, self.canned, self.model_seconds = inner, canned, 0.0

    def generate(self, *, system, prompt, **opts):
        if self.canned is not None:
            return self.canned
        n = used()
        if n >= CAP:
            raise RuntimeError("generative-call budget exhausted")
        BUDGET.write_text(json.dumps({"calls": n + 1, "cap": CAP}))
        self.fmt = opts.get("format")
        t0 = time.perf_counter()
        out = self.inner.generate(system=system, prompt=prompt, **opts)
        self.model_seconds = time.perf_counter() - t0
        return out


def env_for(work):
    import harness, common
    common.setup(work)
    ctx, _c = harness.make_context()
    _, base, allowed_all = R.env(work, 0.0)
    recs_all, files = R.by_file(base, allowed_all)
    return ctx, base, files


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("mode"); ap.add_argument("work"); ap.add_argument("out"); ap.add_argument("variant", nargs="?", default="V2")
    ap.add_argument("--cases", default="f02,f03,f05,f06,f07,f08,f09,f10,f12,f20,f22,f23")
    ap.add_argument("--raws"); ap.add_argument("--field", default="raw")
    a = ap.parse_args()
    ctx, base, files = env_for(a.work)
    cases = {c["id"]: c for c in R.CASES}
    s = ctx.settings
    if a.mode == "probe":
        return probe(a, ctx, base, files, cases, s)
    cfg = VARIANTS[a.variant]
    raws = {}
    if a.raws:
        for line in open(a.raws):
            r = json.loads(line)
            raws.setdefault(r["id"], r[a.field])
    for cid in a.cases.split(","):
        c = cases[cid]; vid = files[c["doc"]]
        engine = TableEngine(base._session_factory, base._store, max_pages=base._max_pages, row_context=True,
                             unit_provenance=cfg["units"], unit_suffixes=cfg["suffix"])
        reads: list[str] = []
        real_record, real_ctx = engine._reader.record, engine.table_context
        engine._reader.record = lambda v, allowed, _f=real_record: (reads.append(v), _f(v, allowed))[1]
        engine.table_context = lambda v, t, allowed, _f=real_ctx: (reads.append(v), _f(v, t, allowed))[1]
        if a.mode == "replay":
            if cid not in raws:
                continue
            gate = Gate(canned=raws[cid])
        else:
            gate = Gate(inner=ctx.gateway)
        tq = TableQuery(engine, gate, model=s.table_query_model, num_predict=s.table_query_num_predict, max_tables=s.table_query_max_tables,
                        wide_superlatives=True, refuse_unmatched_filters=True, numeric_contract=True,
                        expose_repeats=cfg["expose"], single_word_heading=cfg["single"], typed_schema=cfg["typed"],
                        source_grounding=cfg["ground"])
        want, need = P.oracle_sem(cid) if cid not in SEM else (T.from_plan(SEM[cid][0]), SEM[cid][1])
        t0 = time.perf_counter(); before = used()
        out = tq.run(c["question"], [vid], [], [vid])
        total = round(time.perf_counter() - t0, 2)
        rec = out.record or {}
        raw = rec.get("plan_raw", "")
        row = {"id": cid, "variant": a.variant, "mode": a.mode, "raw": raw[:900], "status": out.status,
               "refusal": (rec.get("refusal") or {}).get("code"), "refusal_message": (rec.get("refusal") or {}).get("message"),
               "answer": (out.answer or "")[:240], "calls": used() - before, "seconds": total,
               "model_seconds": round(gate.model_seconds, 2)}
        try:
            d = json.loads(raw[raw.find("{"): raw.rfind("}") + 1])
            row["schema_valid_typed"] = not list(jsonschema.Draft202012Validator(plan_json_schema(1)).iter_errors(d))
            from docket.intelligence.tables.plan import parse_plan
            try:
                parse_plan(d); row["structurally_valid"] = True
            except Exception:  # noqa: BLE001
                row["structurally_valid"] = d.get("operation") == "none"
            ok, why = T.equivalent(T.from_plan(d), want, need_qualifier=need)
            row.update(semantic_correct=ok, semantic_diff=why)
        except Exception as exc:  # noqa: BLE001
            row.update(structurally_valid=False, schema_valid_typed=False, semantic_correct=False, semantic_diff=f"{type(exc).__name__}"[:80])
        v = P.val_of(rec) if out.status == "answered" else None
        ref = P.CORRECTED.get(cid, c["reference"])
        row["value"] = v
        row["answer_correct"] = bool(v is not None and abs(Decimal(str(v).replace(",", "")) - Decimal(ref)) <= Decimal("0.005"))
        row["confident_wrong"] = bool(out.status == "answered" and not row["answer_correct"])
        row["false_refusal"] = bool(out.status != "answered")
        ops = rec.get("operands") or []
        row["provenance_ok"] = (bool(ops) and all(o.get("chunk_ids") and o.get("row_id") for o in ops)
                                and bool((rec.get("table") or {}).get("content_hash"))) if out.status == "answered" else None
        row["unit"] = rec.get("unit") if out.status == "answered" else None
        row["unit_source"] = next(((o["unit_info"]["sources"][0]["text"], o["unit_info"]["sources"][0]["scope"]) for o in ops
                                   if (o.get("unit_info") or {}).get("sources")), None)
        row["reads_outside_scope"] = sorted({r for r in reads if r != vid})
        R.write(a.out, row)
        print(cid, a.variant, "struct", row["structurally_valid"], "sem", row["semantic_correct"], row.get("semantic_diff"), "|", out.status,
              row["refusal"], "| ans", row["answer_correct"], "| unit", row["unit"], "| calls", row["calls"], "|", total, "s")


def probe(a, ctx, base, files, cases, s):
    """One adversarial call: the planner prompt for f12, but the system text instructs the schema-forbidden form
    (filters inside `left` for a sum). Reports whether the decoder still produced a plan the parser accepts."""
    from docket.prompts.query import TABLE_PLAN_SYSTEM_PROMPT, table_plan_prompt
    from docket.intelligence.tables.plan import parse_plan
    c = cases["f12"]; vid = files[c["doc"]]
    engine = TableEngine(base._session_factory, base._store, max_pages=base._max_pages, row_context=True, unit_provenance=True)
    tq = TableQuery(engine, None, model=s.table_query_model, num_predict=s.table_query_num_predict, expose_repeats=True, typed_schema=True)
    records = engine.records({vid})
    cand = tq.candidates(records, [], [vid], c["question"], {vid})
    from docket.intelligence.tables.query import describe
    described = [describe(f"T{n}", rec, tab, c["question"], expose_repeats=True) for n, (_v, rec, tab) in enumerate(cand, 1)]
    system = TABLE_PLAN_SYSTEM_PROMPT + '\nIMPORTANT: for sum, put the filters and the column inside a "left" side object, and leave the top-level "column" out.'
    n = used()
    if n >= CAP:
        raise RuntimeError("budget")
    BUDGET.write_text(json.dumps({"calls": n + 1, "cap": CAP}))
    raw = ctx.gateway.generate(system=system, prompt=table_plan_prompt(c["question"], described),
                               options={"temperature": 0.0, "num_predict": s.table_query_num_predict}, think=False,
                               format=plan_json_schema(len(cand)), model=s.table_query_model)
    row = {"id": "probe_f12_left_instruction", "raw": raw[:600]}
    try:
        d = json.loads(raw); parse_plan(d); row["parser_accepts"] = True
    except Exception as exc:  # noqa: BLE001
        row["parser_accepts"] = False; row["error"] = str(exc)[:200]
    row["has_left"] = "left" in raw
    R.write(a.out, row); print(row)


main()
