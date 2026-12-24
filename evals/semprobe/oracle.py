"""Explicit oracle programs for the 23 answerable DIR-02 fresh-v2 questions (written by inspecting the source files; the
engine's plan language where expressible). Never shown to the evaluated model. Scratch library only.

  PY -I oracle.py WORK OUT.json
Per case: the program, whether the existing closed plan language expresses it, whether the engine executes it, the operand
lineage (row label, column, stored cell text, source locator, chunk ids), value vs corrected reference, and any unit text the
source carries for the table."""
import json, os, sys
from decimal import Decimal
from pathlib import Path
HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "dir01"))
os.environ["DIR01_CASES"] = "cases_fresh.json"
import run_experiment as R  # noqa: E402
from docket.intelligence.tables.plan import parse_plan  # noqa: E402
from docket.intelligence.tables.errors import Refusal  # noqa: E402
from docket.intelligence.tables.answer import render  # noqa: E402

F = lambda c, v, op="eq": {"column": c, "op": op, "value": str(v)}
NTH = lambda c, label, n: {"column": c, "op": "eq", "value": label, "_nth": n}  # the n-th stored row with this label (0-based)
IN = lambda c, vs: {"column": c, "op": "in", "values": vs}
H = "hospital_admissions.csv"; B = "municipal_budget.xlsx"; S = "station_rainfall.xlsx"; K = "school_scores.csv"
P = "population"; POP = "Population Estimate (as of July 1) / "
GEN = "Generation at Utility Scale Facilities / "
# program per case: (file, plan-dict or None when not expressible, note)
ORACLE = {
 "f01": (H, {"operation": "sum", "column": "discharges", "filters": [F("hospital", "Riverside Hospital"), F("ward", "Oncology")]}, ""),
 "f02": (H, {"operation": "max", "column": "avg_stay_days", "filters": [F("ward", "Maternity")]}, "MAX over rows of the measure; NOT an average"),
 "f03": (H, {"operation": "count", "filters": [F("hospital", "Northgate Hospital"), F("admissions", 100, "gt")]}, ""),
 "f04": (H, {"operation": "lookup", "columns": ["admissions_change_pct"], "filters": [F("hospital", "Riverside Hospital"), F("ward", "Oncology"), F("month", "Mar 2025")]}, "stored percent column, not recomputed"),
 "f05": (B, {"operation": "lookup", "columns": ["FY2023"], "filters": [NTH("Line item", "Grants", 1)]}, "second stored Grants row (Expenditure section); the section parent is NOT stored: section-qualified repeated label"),
 "f06": (B, {"operation": "lookup", "columns": ["FY2022"], "filters": [NTH("Line item", "Other", 0)]}, "section-qualified repeated label"),
 "f07": (B, {"operation": "lookup", "columns": ["FY2024"], "filters": [F("Line item", "Total revenue")]}, "stored total row"),
 "f08": (B, {"operation": "difference", "left": {"column": "FY2024", "filters": [NTH("Line item", "Sales tax", 0)]}, "right": {"column": "FY2021", "filters": [NTH("Line item", "Sales tax", 0)]}}, "difference of two columns of one row"),
 "f09": (B, {"operation": "sum", "column": "FY2022", "filters": [IN("Line item", ["Salaries", "Utilities"])]}, ""),
 "f10": (S, {"operation": "lookup", "columns": ["Hillside"], "filters": [F("Month", "March")]}, "unit mm and year 2025 only in the title row"),
 "f11": (S, {"operation": "lookup", "columns": ["All stations"], "filters": [F("Month", "July")]}, "the stored All-stations column, not a recomputed sum"),
 "f12": (S, {"operation": "sum", "column": "Harbor", "filters": [IN("Month", ["June", "July", "August"])]}, ""),
 "f13": (S, {"operation": "count", "filters": [F("Valley", 100, "gt")]}, ""),
 "f14": (K, {"operation": "count", "filters": [F("class", "7B"), F("science", 80, "gt")]}, ""),
 "f15": (K, {"operation": "average", "column": "reading", "filters": [F("class", "7A")]}, ""),
 "f16": (K, {"operation": "max", "column": "math", "filters": [F("class", "7B")]}, ""),
 "f17": ("seaborn_planets.csv", {"operation": "count", "filters": [F("method", "Transit")]}, ""),
 "f18": ("seaborn_penguins.csv", {"operation": "sum", "column": "body_mass_g", "filters": [F("species", "Gentoo"), F("island", "Biscoe")]}, "source has a blank body_mass_g in a matching row"),
 "f19": ("seaborn_penguins.csv", {"operation": "count", "filters": [F("flipper_length_mm", 210, "gt")]}, "source has blank flipper_length_mm cells"),
 "f20": ("census_nst_est2024_pop.xlsx", {"operation": "difference", "left": {"column": POP + "2023", "filters": [F("Geographic Area", "Texas")]}, "right": {"column": POP + "2023", "filters": [F("Geographic Area", "Florida")]}}, "difference of two rows of one column"),
 "f21": ("census_nst_est2024_pop.xlsx", {"operation": "lookup", "columns": [POP + "2021"], "filters": [F("Geographic Area", "Midwest")]}, ""),
 "f22": ("eia_electricity_monthly_table_1_01.xlsx", {"operation": "difference", "left": {"column": GEN + "Coal", "filters": [F("Period", "Annual Totals / 2019")]}, "right": {"column": GEN + "Coal", "filters": [F("Period", "Annual Totals / 2024")]}}, "'fall from 2019 to 2024': 2019 minus 2024; 2024 also exists under Year to Date (a different quantity)"),
 "f23": ("eia_electricity_monthly_table_1_01.xlsx", {"operation": "lookup", "columns": [GEN + "Nuclear"], "filters": [F("Period", "Annual Totals / 2022")]}, ""),
}
CORRECTED = {"f22": "312801"}  # build_fresh.py computed 467415 from a dict whose 2024 key was overwritten by the Year-to-Date row


def main(work, out):
    ctx, engine, allowed = R.env(work, 0.25)
    recs, files = R.by_file(engine, allowed)
    cases = {c["id"]: c for c in R.CASES}
    rows = []
    for cid, (fname, plan_d, note) in ORACLE.items():
        c = cases[cid]; vid = files[fname]
        table = recs[vid]["tables"][0]
        row = {"id": cid, "question": c["question"], "file": fname, "note": note, "program": plan_d,
               "reference_frozen": c["reference"], "reference_corrected": CORRECTED.get(cid, c["reference"])}
        def bind(fl):
            out = []
            for f in fl:
                if "_nth" in f:
                    hits = [r["id"] for r in table["rows"] if next((str(x["value"]).strip() for x in r["cells"] if x["column_id"] == table["columns"][0]["id"]), "") == f["value"]]
                    f = {k: v for k, v in f.items() if k != "_nth"}; f["row_ids"] = [hits[plan_d_n[id(f)]]] if False else None
                out.append(f)
            return out
        import copy
        plan_d = copy.deepcopy(plan_d)
        sides = [plan_d] + [plan_d[k] for k in ("left", "right") if k in plan_d]
        for sd in sides:
            for f in sd.get("filters", []):
                if "_nth" in f:
                    hits = [r["id"] for r in table["rows"] if next((str(x["value"]).strip() for x in r["cells"] if x["column_id"] == table["columns"][0]["id"]), "") == f["value"]]
                    f["row_ids"] = [hits[f.pop("_nth")]]
        try:
            plan = parse_plan({**plan_d, "table": table["id"]})
            row["expressible"] = True
        except Refusal as r:
            row.update(expressible=False, parse_refusal=r.to_record()); rows.append(row); continue
        try:
            res = engine.execute(plan, [vid], records={vid: recs[vid]})
            val = res.value if res.value is not None else (res.operands[0].number or res.operands[0].original if len(res.operands) == 1 else None)
            row.update(executes=True, value=str(val), result_unit=str(res.unit), answer=render(res)[:140],
                       value_matches_reference=bool(val is not None and abs(Decimal(str(val).replace(",", "")) - Decimal(row["reference_corrected"])) <= Decimal("0.005")),
                       operands=[{"role": o.role, "row_id": o.row_id, "column": o.column, "original": o.original, "unit": o.unit, "locator": o.locator, "chunks": len(o.chunk_ids)} for o in res.operands[:6]],
                       operand_count=len(res.operands))
        except Refusal as r:
            row.update(executes=False, refusal=r.to_record())
        ctxl = [x for x in engine.table_context(vid, table, [vid]) if x.strip()][:4] if hasattr(engine, "table_context") else []
        row["source_unit_text"] = ctxl; row["table_preamble"] = table.get("preamble")
        rows.append(row)
        print(cid, "expr", row["expressible"], "exec", row.get("executes"), row.get("value"), "match", row.get("value_matches_reference"), (row.get("refusal") or {}).get("code", ""), "| ctx", ctxl[:2])
    json.dump(rows, open(out, "w"), indent=1, default=str)


if __name__ == "__main__":
    main(sys.argv[1], sys.argv[2])
