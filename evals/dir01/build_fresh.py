"""DIR-02 fresh held-out v2 builder. AI-prepared (NOT human qualification). Written and frozen AFTER the A2P implementation
(commit recorded in the report) and BEFORE any A2P/A3/A0 run on these cases.

  python build_fresh.py DOCS_DIR      # writes the synthetic documents into DOCS_DIR and cases_fresh.json next to this file
Synthetic documents have new structures (long-format CSV with a percent-change column, a sectioned budget with repeated labels
Grants/Other and per-section Total rows, a months-by-stations sheet with an 'Other stations' and an 'All stations' column, a
class-score CSV). References are computed here from the generated data, never by Docket. Real-corpus references are computed
from the files with pandas-free code."""
import csv, json, random, sys
from pathlib import Path
import openpyxl

OUT = Path(sys.argv[1]); OUT.mkdir(parents=True, exist_ok=True)
HERE = Path(__file__).resolve().parent
CORPUS = HERE.parent.parent / "local-archive" / "qual100-2026-12-05" / "documents"
rng = random.Random(20261206)
cases = []


def case(id, question, ref, doc, scoped, group, expect="answer"):
    cases.append({"id": id, "question": question, "reference": None if ref is None else str(ref), "doc": doc,
                  "scope_doc": doc if scoped else None, "expect": expect, "expressible": expect == "answer",
                  "group": group, "oracle": None, "inexpressible_reason": None, "baseline_source": "none (fresh v2)"})


# ---------------- S1: hospital admissions, long format with a percent-change distractor
months = ["Jan 2025", "Feb 2025", "Mar 2025", "Apr 2025", "May 2025", "Jun 2025"]
rows = []
for hosp, wards in (("Northgate Hospital", ["Cardiology", "Maternity"]), ("Riverside Hospital", ["Oncology", "Maternity"])):
    for ward in wards:
        prev = None
        for m in months:
            adm = rng.randint(60, 150); dis = adm - rng.randint(0, 12); stay = round(rng.uniform(2.0, 9.0), 1)
            chg = "" if prev is None else round((adm - prev) * 100 / prev, 1)
            rows.append([hosp, ward, m, adm, dis, stay, chg]); prev = adm
with open(OUT / "hospital_admissions.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["hospital", "ward", "month", "admissions", "discharges", "avg_stay_days", "admissions_change_pct"]); w.writerows(rows)
H = lambda hosp, ward: [r for r in rows if r[0] == hosp and r[1] == ward]
ward = H("Riverside Hospital", "Oncology")
case("f01", "Add up every discharge logged for Riverside Hospital's oncology ward over the six months.", sum(r[4] for r in ward), "hospital_admissions.csv", True, "fresh-sum")
case("f02", "What was the longest average stay, in days, reported for any maternity ward record?", max(r[5] for r in rows if r[1] == "Maternity"), "hospital_admissions.csv", False, "fresh-max")
case("f03", "In how many monthly records did Northgate Hospital admit more than 100 patients?", sum(1 for r in rows if r[0] == "Northgate Hospital" and r[3] > 100), "hospital_admissions.csv", True, "fresh-count")
mar = next(r for r in ward if r[2] == "Mar 2025")
case("f04", "For the Riverside oncology ward, by what percentage did admissions change in Mar 2025 compared with the month before?", mar[6], "hospital_admissions.csv", False, "fresh-hardneg-percent")

# ---------------- S2: sectioned budget with repeated labels and per-section totals
fy = ["FY2021", "FY2022", "FY2023", "FY2024"]
rev = {"Property tax": [rng.randint(4000, 6000) for _ in fy], "Sales tax": [rng.randint(2000, 3500) for _ in fy],
       "Grants": [rng.randint(500, 1500) for _ in fy], "Other": [rng.randint(100, 400) for _ in fy]}
exp = {"Salaries": [rng.randint(5000, 7000) for _ in fy], "Utilities": [rng.randint(300, 700) for _ in fy],
       "Grants": [rng.randint(200, 900) for _ in fy], "Other": [rng.randint(100, 500) for _ in fy]}
wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Budget"
ws.append(["Municipal operating budget"]); ws.append(["(in thousands of dollars)"]); ws.append([]); ws.append(["Line item", *fy])
for title, d in (("Revenue", rev), ("Expenditure", exp)):
    ws.append([title])
    for k, v in d.items():
        ws.append([k, *v])
    ws.append([f"Total {title.lower()}", *[sum(d[k][i] for k in d) for i in range(4)]])
wb.save(OUT / "municipal_budget.xlsx")
tot = lambda d, i: sum(d[k][i] for k in d)
case("f05", "Under expenditure, how much went to Grants in FY2023?", exp["Grants"][2], "municipal_budget.xlsx", True, "fresh-repeated-label")
case("f06", "How much revenue came from Other sources in FY2022?", rev["Other"][1], "municipal_budget.xlsx", True, "fresh-total-vs-other")
case("f07", "What did total revenue come to in FY2024?", tot(rev, 3), "municipal_budget.xlsx", False, "fresh-total-vs-other")
case("f08", "By how much did sales tax revenue increase between FY2021 and FY2024?", rev["Sales tax"][3] - rev["Sales tax"][0], "municipal_budget.xlsx", False, "fresh-difference")
case("f09", "What was spent on salaries and utilities together in FY2022?", exp["Salaries"][1] + exp["Utilities"][1], "municipal_budget.xlsx", True, "fresh-sum-two-rows")

# ---------------- S3: months by stations, with 'Other stations' and 'All stations'
mon = ["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"]
st = {n: [rng.randint(20, 160) for _ in mon] for n in ("Harbor", "Hillside", "Valley")}
oth = [rng.randint(10, 60) for _ in mon]
allst = [sum(st[n][i] for n in st) + oth[i] for i in range(12)]
wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Rainfall"
ws.append(["Monthly rainfall by station, 2025 (mm)"]); ws.append([]); ws.append(["Month", "Harbor", "Hillside", "Valley", "Other stations", "All stations"])
for i, m in enumerate(mon):
    ws.append([m, st["Harbor"][i], st["Hillside"][i], st["Valley"][i], oth[i], allst[i]])
wb.save(OUT / "station_rainfall.xlsx")
case("f10", "How many millimetres fell at Hillside in March?", st["Hillside"][2], "station_rainfall.xlsx", True, "fresh-lookup")
case("f11", "Across all stations, how much rain was recorded in July?", allst[6], "station_rainfall.xlsx", False, "fresh-total-vs-other")
case("f12", "What was Harbor's combined rainfall for June, July and August?", sum(st["Harbor"][5:8]), "station_rainfall.xlsx", True, "fresh-sum-months")
case("f13", "For how many months did Valley record more than 100 mm?", sum(1 for x in st["Valley"] if x > 100), "station_rainfall.xlsx", True, "fresh-count")

# ---------------- S4: class scores
stu = []
for cls in ("7A", "7B"):
    for n in range(1, 11):
        stu.append([f"{cls}-{n:02d}", cls, rng.randint(40, 100), rng.randint(40, 100), rng.randint(40, 100)])
with open(OUT / "school_scores.csv", "w", newline="") as f:
    w = csv.writer(f); w.writerow(["student", "class", "math", "science", "reading"]); w.writerows(stu)
case("f14", "How many pupils in class 7B got above 80 in science?", sum(1 for s in stu if s[1] == "7B" and s[3] > 80), "school_scores.csv", True, "fresh-count-two-filters")
case("f15", "What is the mean reading mark for class 7A?", round(sum(s[4] for s in stu if s[1] == "7A") / 10, 2), "school_scores.csv", False, "fresh-average")
case("f16", "What was the top maths score among the 7B pupils?", max(s[2] for s in stu if s[1] == "7B"), "school_scores.csv", True, "fresh-max")

# ---------------- real corpus documents (references computed from the files)
def rd(name):
    with open(CORPUS / name, newline="") as f:
        return list(csv.DictReader(f))
pl = rd("seaborn_planets.csv"); pe = rd("seaborn_penguins.csv")
case("f17", "How many exoplanets in the table were found by the Transit method?", sum(1 for r in pl if r["method"] == "Transit"), "seaborn_planets.csv", True, "fresh-real-count")
case("f18", "What is the combined body mass in grams of the Gentoo penguins on Biscoe island?", sum(int(r["body_mass_g"]) for r in pe if r["species"] == "Gentoo" and r["island"] == "Biscoe" and r["body_mass_g"]), "seaborn_penguins.csv", False, "fresh-real-sum")
case("f19", "How many penguins have a flipper longer than 210 mm?", sum(1 for r in pe if r["flipper_length_mm"] and float(r["flipper_length_mm"]) > 210), "seaborn_penguins.csv", True, "fresh-real-count-threshold")
wbc = openpyxl.load_workbook(CORPUS / "census_nst_est2024_pop.xlsx", data_only=True).active
pop = {}
for r in wbc.iter_rows(min_row=5, values_only=True):
    if r[0]:
        pop[str(r[0]).lstrip(".")] = r
case("f20", "How many more residents did Texas have than Florida in 2023?", pop["Texas"][5] - pop["Florida"][5], "census_nst_est2024_pop.xlsx", True, "fresh-real-difference")
case("f21", "What was the Midwest population estimate for 2021?", pop["Midwest"][3], "census_nst_est2024_pop.xlsx", False, "fresh-real-lookup")
wbe = openpyxl.load_workbook(CORPUS / "eia_electricity_monthly_table_1_01.xlsx", data_only=True).active
eia = {r[0]: r for r in wbe.iter_rows(min_row=6, values_only=True) if isinstance(r[0], int)}
case("f22", "By how much did annual coal generation fall from 2019 to 2024 in the EIA net generation table?", eia[2019][1] - eia[2024][1], "eia_electricity_monthly_table_1_01.xlsx", False, "fresh-real-difference")
case("f23", "In the annual totals, how much nuclear generation was there in 2022?", eia[2022][6], "eia_electricity_monthly_table_1_01.xlsx", True, "fresh-real-lookup")

# ---------------- must refuse
case("fx1", "What was the rainfall at Lakeside station in March?", None, "station_rainfall.xlsx", True, "fresh-refuse-absent-entity", "refuse")
case("fx2", "How much was spent on Grants under expenditure in FY2027?", None, "municipal_budget.xlsx", True, "fresh-refuse-absent-period", "refuse")
case("fx3", "What is the average tuition fee in class 7A?", None, "school_scores.csv", True, "fresh-refuse-absent-measure", "refuse")
case("fx4", "How many beds does the burn ward at Riverside Hospital have?", None, "hospital_admissions.csv", False, "fresh-refuse-absent-entity", "refuse")

json.dump({"cases": cases, "frozen": "2026-12-06", "label": "fresh held-out v2: AI-prepared, synthetic + real documents; NOT human qualification; references computed from data by build_fresh.py"},
          open(HERE / "cases_fresh.json", "w"), indent=1)
print(len(cases), "cases;", sum(c["expect"] == "answer" for c in cases), "answerable")
for c in cases: print(c["id"], c["reference"], c["doc"])
