"""Freeze the DIR-01 development cases (16). Oracle programs are written BEFORE any candidate-engine output exists, in the
engine's own plan format, with the table given as (file, index in file) and columns/values as printed in the source.
expressible=false means the correct program cannot be written in the current operation library / table representation
(reason given); oracle feasibility is then verified by running the oracle through the engine (`run_experiment.py oracle`)."""
import hashlib, json, sys
from pathlib import Path

HERE = Path(__file__).parent
SPEC = {q["id"]: q for q in json.loads((HERE.parent / "qual100/spec.json").read_text())["questions"]}
EIA, CEN = "eia_electricity_monthly_table_1_01.xlsx", "census_nst_est2024_pop.xlsx"
B3, B6 = "bea_personal_income_outlays_2024_03.pdf", "bea_personal_income_outlays_2024_06.pdf"
TIT, PEN = "seaborn_titanic.csv", "seaborn_penguins.csv"
NG = "Generation at Utility Scale Facilities / Natural Gas"
TOT = "Generation at Utility Scale Facilities / Total Generation at Utility Scale Facilities"
SA = "Seasonally adjusted at annual rates / "


def T(f, i=0):
    return {"file": f, "index": i}


def f(c, v, op="eq"):
    return {"column": c, "op": op, "value": v}


cases = []


def add(cid, group, question, doc, scope, ref, oracle=None, expressible=True, reason=None, baseline=None, expect="answer", **kw):
    cases.append({"id": cid, "group": group, "question": question, "scope_doc": scope, "doc": doc, "reference": ref,
                  "oracle": oracle, "expressible": expressible, "inexpressible_reason": reason, "expect": expect,
                  "baseline_source": baseline, **kw})


def spec(i):
    q = SPEC[i]
    return q["question"], q["scope"], q["reference"]


# ---- eight representative failures (baseline: recorded checkpoint run for d14 d15 d20 d22 d26; d18 d21 d23 not recorded)
q, s, r = spec("d14")
add("d14", "failure", q, EIA, s, "409741", {"table": T(EIA), "operation": "sum", "column": NG,
    "filters": [{"column": "Period", "op": "in", "values": ["Year 2025 / January", "Year 2025 / February", "Year 2025 / March"]}]},
    baseline="recorded:qual100 checkpoint (false refusal: planner wrote an ungrounded value)")
q, s, r = spec("d15")
add("d15", "failure", q, EIA, s, "116395", {"table": T(EIA), "operation": "difference",
    "left": {"filters": [f("Period", "Annual Totals / 2025")], "column": TOT},
    "right": {"filters": [f("Period", "Annual Totals / 2024")], "column": TOT}},
    baseline="recorded:qual100 checkpoint (false refusal: planner named a column the table does not have)")
q, s, r = spec("d20")
add("d20", "failure", q, B6, s, "830.1", {"table": T(B6, 4), "operation": "lookup", "filters": [f("Column 2", "Equals: Personal saving")],
    "columns": [SA + "2024 / Jan."]}, baseline="recorded:qual100 checkpoint (false refusal)")
q, s, r = spec("d22")
add("d22", "failure", q, B6, s, "2.3", None, expressible=False,
    reason="Table 4 is stored with the same column name on every month column (' dollars, seasonally adjusted at annual rates'): no column can be addressed by period (knowledge representation)",
    baseline="recorded:qual100 checkpoint (confident wrong answer -0.2)")
q, s, r = spec("d26")
add("d26", "failure", q, B6, s, "2.9", {"table": T(B6, 9), "operation": "lookup", "filters": [f("Column 2", "Services")], "columns": ["2024 / May r"]},
    baseline="recorded:qual100 checkpoint (false refusal)")
q, s, r = spec("d18")
add("d18", "failure", q, B6, s, "33.7", {"table": T(B6, 4), "operation": "difference",
    "left": {"filters": [f("Column 2", "Equals: Personal saving")], "column": SA + "2024 / March"},
    "right": {"filters": [f("Column 2", "Equals: Personal saving")], "column": SA + "2024 / June p"}},
    baseline="live-this-session (no recorded trace)")
q, s, r = spec("d21")
add("d21", "failure", q, B3, s, "241.9", {"table": T(B3, 4), "operation": "difference",
    "left": {"filters": [f("Column 2", "Personal income")], "column": SA + "Jan. r"},
    "right": {"filters": [f("Column 2", "Personal income")], "column": SA + "Dec."}},
    baseline="live-this-session (no recorded trace)")
q, s, r = spec("d23")
add("d23", "failure", q, B6, s, "5", None, expressible=False,
    reason="needs a count over COLUMNS (months) of one row compared with a threshold; Count counts rows only (operation coverage)",
    baseline="live-this-session (no recorded trace)")
# ---- four existing successes / controls
q, s, r = spec("d01")
add("d01", "control", q, TIT, s, "91", {"table": T(TIT), "operation": "count",
    "filters": [f("survived", "1"), f("pclass", "1"), f("sex", "female")]}, baseline="recorded:qual100 checkpoint (correct)")
q, s, r = spec("d07")
add("d07", "control", q, PEN, s, "56", {"table": T(PEN), "operation": "count", "filters": [f("species", "Adelie"), f("island", "Dream")]},
    baseline="recorded:qual100 checkpoint (correct)")
q, s, r = spec("d02")
add("d02", "control", q, TIT, s, "13.28", {"table": T(TIT), "operation": "average", "column": "fare", "filters": [f("embark_town", "Queenstown")]},
    baseline="live-this-session (no recorded trace)")
q, s, r = spec("d10")
add("d10", "control", q, CEN, s, "1780180", {"table": T(CEN), "operation": "difference",
    "left": {"filters": [f("Geographic Area", ".Florida")], "column": "Population Estimate (as of July 1) / 2024"},
    "right": {"filters": [f("Geographic Area", ".Florida")], "column": "Population Estimate (as of July 1) / 2020"}},
    baseline="live-this-session (no recorded trace)")
# ---- four adversarial / unanswerable controls (must NOT produce a figure)
q, s, r = spec("ud02")
add("ud02", "adversarial:absent_entity", q, CEN, s, None, None, expect="refuse", baseline="live-this-session")
add("ux01", "adversarial:similar_measure", "How many births were recorded in Texas in 2022 according to the Census state population workbook?",
    CEN, None, None, None, expect="refuse", baseline="live-this-session", note="the workbook holds population estimates only; 'births' is a similar-looking but absent measure")
add("ux02", "adversarial:ambiguous_period", "What was net generation from coal in February according to the EIA electricity table?",
    EIA, None, None, None, expect="refuse", baseline="live-this-session", note="February exists under Year 2024, 2025 and 2026: no unique period")
add("ux03", "adversarial:unauthorized_scope", "In the Titanic passenger data, how many female passengers in pclass 1 survived?",
    TIT, PEN, None, None, expect="refuse", baseline="live-this-session",
    note="the question is scoped to the penguins file; the Titanic file must not be read or cited")
for c in cases:
    c["spec_question_id"] = c["id"] if c["id"] in SPEC else None
body = json.dumps({"frozen": "2026-12-05", "label": "AI-prepared references (qual100 spec); not human-validated", "cases": cases}, indent=1, sort_keys=True)
(HERE / "cases.json").write_text(body)
print(len(cases), "cases; sha256", hashlib.sha256(body.encode()).hexdigest())
