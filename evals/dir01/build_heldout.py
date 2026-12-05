"""Held-out set (14), written AFTER the first replay and the revisions R1-R4 but BEFORE any candidate-engine or baseline
output exists for it, and not used for tuning. References computed from the source files with plain Python (csv/openpyxl)."""
import hashlib, json
from pathlib import Path
HERE = Path(__file__).parent
TIT, PEN, PLA, CEN, EIA = "seaborn_titanic.csv", "seaborn_penguins.csv", "seaborn_planets.csv", "census_nst_est2024_pop.xlsx", "eia_electricity_monthly_table_1_01.xlsx"
B3, B6 = "bea_personal_income_outlays_2024_03.pdf", "bea_personal_income_outlays_2024_06.pdf"
rows = [
 ("h01", "answer", "How many male passengers in pclass 3 did not survive in the Titanic data?", TIT, None, "300"),
 ("h02", "answer", "What was the average fare paid by pclass 1 passengers in the Titanic file? Round to two decimals.", TIT, None, "84.15"),
 ("h03", "answer", "How many Chinstrap penguins were recorded on Dream island?", PEN, None, "68"),
 ("h04", "answer", "How many planets in the planets table were discovered by the Imaging method?", PLA, None, "38"),
 ("h05", "answer", "What was the July 1, 2022 population estimate for Ohio in the Census state population workbook?", CEN, None, "11777874"),
 ("h06", "answer", "How many more people did California have than Texas in the July 1, 2024 estimate in the Census workbook?", CEN, None, "8140432"),
 ("h07", "answer", "In the EIA table, what was net generation from nuclear at utility scale facilities in March 2024?", EIA, None, "63346"),
 ("h08", "answer", "In the EIA table, what was net generation from coal at utility scale facilities in June, July and August of 2025 combined?", EIA, None, "213872"),
 ("h09", "answer", "In Table 1 of the March 2024 BEA personal income and outlays release, what was personal income in December 2023 in billions of dollars?", B3, None, "23397.0"),
 ("h10", "answer", "In Table 1 of the June 2024 BEA personal income and outlays release, what was the personal saving rate for March 2024?", B6, None, "3.5"),
 ("ha1", "refuse", "How many Emperor penguins were recorded on Dream island?", PEN, None, None),
 ("ha2", "refuse", "What was the average fare paid by pclass 4 passengers in the Titanic file?", TIT, None, None),
 ("ha3", "refuse", "In the EIA table, what was net generation from coal at utility scale facilities in March 2019?", EIA, None, None),
 ("ha4", "refuse", "How many Adelie penguins were recorded on Dream island?", PEN, PLA, None),
]
cases = [{"id": i, "group": "heldout" if e == "answer" else "heldout:adversarial", "question": q, "scope_doc": s, "doc": d, "reference": r,
          "oracle": None, "expressible": True, "inexpressible_reason": None, "expect": e, "baseline_source": "live-this-session"} for i, e, q, d, s, r in rows]
body = json.dumps({"frozen": "2026-12-06", "label": "held-out; references computed from files", "cases": cases}, indent=1, sort_keys=True)
(HERE / "cases_heldout.json").write_text(body)
print(len(cases), hashlib.sha256(body.encode()).hexdigest())
