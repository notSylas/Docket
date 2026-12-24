"""Operand/measure/period/unit/coordinate/version provenance check for every ANSWERED case (scratch library only).

  DIR01_CASES=cases_v2.json PY -I verify_provenance.py WORK OUT.jsonl --variant A2P
Checks per answered case: authorization (cited documents and table version inside the allowed scope), version id and content
hash present and belonging to the cited table, every operand has row/column ids, a locator with a row, chunk ids and a source
cell text, operand set (row_id, column_id) and units EQUAL to the oracle program executed through the engine (when the case
has an oracle), and the computed value equals the reference."""
import argparse, json, sys
from decimal import Decimal
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent))
import run_experiment as R  # noqa: E402

ap = argparse.ArgumentParser(); ap.add_argument("work"); ap.add_argument("out"); ap.add_argument("--variant", default="A2P")
a = ap.parse_args()


def _coord(loc):  # a source coordinate: PDF page + box, CSV record + column, or spreadsheet sheet + row
    return bool((loc.get("page") is not None and loc.get("bbox")) or loc.get("record") is not None or (loc.get("sheet") is not None and loc.get("row") is not None))
from docket.intelligence.tables import candidates as C  # noqa: E402
from docket.intelligence.tables.captions import DocumentCaptions  # noqa: E402
variant = getattr(C, a.variant)
ctx, engine, allowed_all = R.env(a.work, 0.25 if variant.construction_fixes else 0.0)
recs_all, files = R.by_file(engine, allowed_all)
vid_name = {v: r["identity"]["file_name"] for v, r in recs_all.items()}
embedder = R._CountingEmbedder(ctx.gateway) if variant.semantic else None
from docket.intelligence.tables.plan import parse_plan  # noqa: E402
def _plan(rec):
    return parse_plan(rec["plan"])
for case in R.CASES:
    allowed = R.scope_ids(case, files, allowed_all)
    recs = engine.records(allowed)
    capf = DocumentCaptions(engine, allowed, recs) if variant.captions else None
    out = C.CandidateEngine(engine, limit=32, variant=variant, captions=(lambda v, t: capf(v, t)) if capf else None,
                            **({"embedder": embedder} if embedder else {})).run(case["question"], allowed, [], [])
    if out.status != "answered":
        continue
    rec = out.record or {}
    ops = rec.get("operands") or []
    tbl = rec.get("table") or {}
    checks = {}
    checks["authorized_scope"] = tbl.get("evidence_version_id") in allowed and (not case.get("scope_doc") or vid_name.get(tbl.get("evidence_version_id")) == case["scope_doc"])
    checks["cited_documents_in_scope"] = all((not case.get("scope_doc")) or e.source_display_name == case["scope_doc"] for e in out.evidence)
    checks["version_and_hash"] = bool(tbl.get("evidence_version_id")) and bool(tbl.get("content_hash")) and tbl.get("document") == vid_name.get(tbl.get("evidence_version_id"))
    checks["operands_present"] = len(ops) > 0
    checks["operand_coordinates"] = all(o.get("row_id") and o.get("column_id") and _coord(o.get("locator") or {}) and o.get("chunk_ids") and o.get("original") is not None for o in ops)
    checks["citations_rendered"] = bool(out.evidence) and all(e.citation_label for e in out.evidence)
    computed = rec.get("result") if rec.get("result") is not None else R._lookup_value(rec)
    checks["value_equals_reference"] = bool(computed is not None and case["reference"] is not None and abs(Decimal(str(computed)) - Decimal(case["reference"])) <= Decimal("0.005"))
    detail = {"operand_columns": sorted({o["column"] for o in ops}), "operand_count": len(ops), "units": sorted({str(o.get("unit")) for o in ops})}
    if case["oracle"]:
        plan, ovid = R.resolve_oracle(case, recs_all, files)
        res = engine.execute(plan, [ovid], records={ovid: recs_all[ovid]})
        count = res.operation == "count"  # a count's operands are the qualifying rows (the counted column is not a measure)
        want = {(o.row_id, None if count else o.column_id) for o in res.operands}; got = {(o["row_id"], None if count else o["column_id"]) for o in ops}
        checks["operands_equal_oracle"] = want == got
        idx = R.table_index(recs_all)
        checks["program_equals_oracle"] = R.plan_sig(plan, list(idx[plan.table])) == R.plan_sig(out.candidate_plan if hasattr(out, "candidate_plan") else _plan(rec), list(idx[plan.table]))
        checks["units_equal_oracle"] = sorted({str(o.unit) for o in res.operands}) == detail["units"]
        detail["oracle_operand_count"] = len(res.operands)
    row = {"id": case["id"], "variant": a.variant, "question": case["question"], "answer": (out.answer or "")[:160],
           "checks": checks, "all_ok": all(checks.values()), **detail}
    R.write(a.out, row)
    print(case["id"], "OK" if row["all_ok"] else "FAIL " + str([k for k, v in checks.items() if not v]), detail["operand_columns"][:2], detail["operand_count"])
