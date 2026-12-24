"""R0-R3 controlled evaluation of the H1 representation changes over the 23 fresh-v2 oracle programs (zero model calls).

  PY -I h1_eval.py WORK VARIANT OUT.json      VARIANT: R0 (existing library, defaults) | R1 (section evidence library) |
                                              R2 (R1 + unit provenance) | R3 (R2 + one-word heading grounding)
Oracle execution success is NOT end-to-end answer accuracy: no planner is involved. The truth operand set comes from the
row-id-bound oracle executed on the R0 library (results/h1_truth.json, written when VARIANT is R0)."""
import copy, json, os, sys
from decimal import Decimal
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE)); sys.path.insert(0, str(HERE.parent / "dir01"))
os.environ["DIR01_CASES"] = "cases_fresh.json"
import run_experiment as R  # noqa: E402
import oracle as O  # noqa: E402
from docket.intelligence.tables.engine import TableEngine  # noqa: E402
from docket.intelligence.tables.errors import Refusal  # noqa: E402
from docket.intelligence.tables.plan import parse_plan  # noqa: E402
from docket.intelligence.tables.question import check_plan  # noqa: E402

variant_name, out_path = sys.argv[2], sys.argv[3]
UNITS = variant_name in ("R2", "R3")
if variant_name in ("R0", "R1"):  # the pre-H1 unit parsing: any measure word inside a parenthetical counts, "in" included
    import re as _re
    from docket.intelligence.tables import units as _units
    _units.measure_tokens = lambda part: {w for w in _re.findall(r"[a-z°²³0-9]+", part.lower()) if w in _units._MEASURES}
MIN_RUN = 1 if variant_name == "R3" else None
Q = lambda col, section, label: {"column": col, "op": "eq", "value": f"{section} / {label}"}  # noqa: E731
# expected hierarchy of the rows an oracle reads (None: the source has no section above them)
PATH = {"f05": ["Expenditure"], "f06": ["Revenue"], "f07": ["Revenue"], "f08": ["Revenue"], "f09": ["Expenditure"], "f22": ["Annual Totals"], "f23": ["Annual Totals"]}
# the unit the SOURCE states for the operand column (None: nothing stated; f13/f19 are counts of values stated in mm)
UNIT = {"f02": "days", "f04": "%", "f05": "USD thousands", "f06": "USD thousands", "f07": "USD thousands", "f08": "USD thousands",
        "f09": "USD thousands", "f10": "mm", "f11": "mm", "f12": "mm", "f13": "mm", "f18": "g", "f19": "mm",
        "f22": "thousands megawatthours", "f23": "thousands megawatthours"}
COUNTS = {"f03", "f13", "f14", "f17", "f19"}  # the result of a count has no unit


def named_forms(cid):
    fname, plan, note = O.ORACLE[cid]
    plain = copy.deepcopy(plan)
    for part in [plain, *[plain[k] for k in ("left", "right") if k in plain]]:
        for f in part.get("filters", []):
            if "_nth" in f:
                f.pop("_nth")
    forms = [("plain", plain)]
    sec = {"f05": "Expenditure", "f06": "Revenue", "f07": "Revenue", "f08": "Revenue", "f09": "Expenditure"}.get(cid)
    if sec:
        q = copy.deepcopy(plain)
        for part in [q, *[q[k] for k in ("left", "right") if k in q]]:
            for f in part.get("filters", []):
                if f["op"] == "in":
                    f["values"] = [f"{sec} / {v}" for v in f["values"]]
                elif f["column"] == "Line item":
                    f["value"] = f"{sec} / {f['value']}"
        forms.append(("qualified", q))
    return fname, forms


def fingerprint(operands):
    out = set()
    for o in operands:
        loc = o["locator"] if isinstance(o, dict) else o.locator
        col = o["column"] if isinstance(o, dict) else o.column
        out.add((str(loc.get("sheet", "")), str(loc.get("row", loc.get("record", ""))), str(loc.get("cell", loc.get("column", ""))), col))
    return [list(x) for x in sorted(out)]


def main():
    ctx, base, allowed_all = R.env(sys.argv[1], 0.0)
    engine = TableEngine(base._session_factory, base._store, max_pages=base._max_pages, row_context=True, unit_provenance=UNITS, unit_suffixes=bool(os.environ.get("H1_SUFFIX")))
    recs_all, files = R.by_file(engine, allowed_all)
    cases = {c["id"]: c for c in R.CASES}
    truth_file = HERE / "results" / "h1_truth.json"
    truth = json.loads(truth_file.read_text()) if truth_file.exists() and variant_name != "R0" else {}
    rows, new_truth = [], {}
    for cid in O.ORACLE:
        c = cases[cid]; fname, forms = named_forms(cid)
        vid = files[fname]; recs = engine.records([vid]); table = recs[vid]["tables"][0]
        ref = O.CORRECTED.get(cid, c["reference"])
        row = {"id": cid, "variant": variant_name, "sections_in_table": any(r.get("role") == "section" for r in table["rows"]),
               "table_bytes_rows": len(table["rows"])}
        if variant_name == "R0":  # truth operands: the row-id-bound oracle on the existing library
            fn, plan_d, _n = O.ORACLE[cid]
            pd = copy.deepcopy(plan_d)
            for part in [pd, *[pd[k] for k in ("left", "right") if k in pd]]:
                for f in part.get("filters", []):
                    if "_nth" in f:
                        hits = [r["id"] for r in table["rows"] if next((str(x["value"]).strip() for x in r["cells"] if x["column_id"] == table["columns"][0]["id"]), "") == f["value"]]
                        f["row_ids"] = [hits[f.pop("_nth")]]
            try:
                res = engine.execute(parse_plan({**pd, "table": table["id"]}), [vid], records=recs)
                new_truth[cid] = fingerprint(res.operands)
            except Refusal as r:
                new_truth[cid] = None
        attempts = []
        chosen = None
        for tag, plan_d in forms:
            try:
                plan = parse_plan({**plan_d, "table": table["id"]})
                res = engine.execute(plan, [vid], records=recs)
                chosen = (tag, plan, res)
                attempts.append({"form": tag, "ok": True})
                break
            except Refusal as r:
                attempts.append({"form": tag, "ok": False, "code": r.code, "missing_kind": r.to_record().get("missing_kind"), "message": r.message[:140]})
        row["attempts"] = attempts
        row["executes_by_name"] = chosen is not None
        if chosen is None:
            row["refusal"] = attempts[-1]
            # unit statement for the column even when execution refuses (the source states it independent of the blank cell)
            if UNITS:
                from docket.intelligence.tables.engine import _Context
                p0 = O.ORACLE[cid][1]
                want_col = p0.get("column") or p0["filters"][0]["column"]
                col = next(x for x in table["columns"] if x["name"] == want_col)
                info = engine._unit_of(_Context(vid, recs[vid], table, {}), table["rows"][0], col)
                row["unit_info_without_execution"] = info.to_record()["status"], (None if info.unit is None else str(info.unit))
            rows.append(row); continue
        tag, plan, res = chosen
        val = res.value if res.value is not None else (res.operands[0].number or res.operands[0].original if len(res.operands) == 1 else None)
        row.update(form=tag, value=str(val), value_correct=bool(val is not None and abs(Decimal(str(val).replace(",", "")) - Decimal(ref)) <= Decimal("0.005")))
        fp = fingerprint(res.operands); want = (truth or {}).get(cid) if variant_name != "R0" else new_truth.get(cid)
        row["operands_match_truth"] = (fp == want) if want is not None else None
        # hierarchy: the section path of the rows read
        sec_paths = {tuple((next(r for r in table["rows"] if r["id"] == o.row_id).get("context") or {}).get("path") or []) for o in res.operands}
        row["row_paths"] = [list(p) for p in sorted(sec_paths)][:3]
        exp = PATH.get(cid)
        row["hierarchy_ok"] = None if exp is None else (sec_paths == {tuple(exp)})
        # unit
        exp_u = UNIT.get(cid)
        result_unit = None if res.unit in (None, "no stated unit") else res.unit
        want_result = None if cid in COUNTS else exp_u
        row["result_unit"] = result_unit
        row["unit_expected"] = want_result
        row["unit_result_correct"] = result_unit == want_result
        if UNITS:
            statuses = {(o.unit_info or {}).get("status") for o in res.operands}
            ops_units = {o.unit for o in res.operands if o.unit}
            row["operand_unit_statuses"] = sorted(s for s in statuses if s)
            row["operand_unit_correct"] = (ops_units == ({exp_u} if exp_u else set())) and (statuses <= ({"stated"} if exp_u else {"not_stated"}))
            first = next((o.unit_info for o in res.operands if o.unit_info and o.unit_info["status"] == "stated"), None)
            row["unit_source"] = (first["sources"][0]["text"], first["sources"][0]["scope"], first["sources"][0]["origin"]) if first else None
        # operand provenance
        row["provenance_ok"] = bool(res.operands) and all(
            o.chunk_ids and o.row_id and o.column_id and (o.locator.get("cell") or o.locator.get("record") is not None or o.locator.get("page") is not None) for o in res.operands) \
            and bool(res.table.get("evidence_version_id")) and bool(res.table.get("content_hash"))
        # plan check (guard) on the executed named plan
        try:
            check_plan(plan, c["question"], recs[vid], table, wide_superlatives=True,
                       context=tuple(engine.table_context(vid, table, [vid])), heading_min_run=MIN_RUN)
            row["guard"] = "accepts"
        except Refusal as r:
            row["guard"] = f"refuses: {r.code}"; row["guard_message"] = r.message[:120]
        # authorization: the same plan against a scope that excludes the document reads nothing
        other = next(v for v in allowed_all if v != vid)
        try:
            engine.execute(plan, [other], records=engine.records([other]))
            row["reads_outside_scope"] = True
        except Refusal:
            row["reads_outside_scope"] = False
        row["cited_documents"] = sorted({e.source_display_name for e in res.evidence})
        rows.append(row)
    if variant_name == "R0":
        truth_file.parent.mkdir(exist_ok=True); truth_file.write_text(json.dumps(new_truth, indent=1))
    json.dump(rows, open(out_path, "w"), indent=1, default=str)
    for r in rows:
        print(r["id"], "exec" if r["executes_by_name"] else "REFUSED", r.get("form"), "val", r.get("value_correct"), "ops", r.get("operands_match_truth"), "hier", r.get("hierarchy_ok"), "unit", r.get("unit_result_correct"), r.get("result_unit"), "guard", r.get("guard"), "|", (r.get("refusal") or {}).get("code"))


main()
