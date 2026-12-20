"""Second development set: new synthetic workbooks, different conventions from the first corpus. Agent-authored, so it is
not independent qualification. Frozen (SHA256SUMS) before any candidate ran on it."""
import json, pathlib
import openpyxl

HERE = pathlib.Path(__file__).resolve().parent
DOCS = HERE / "docs"
DOCS.mkdir(exist_ok=True)


def book(name, sheets):
    wb = openpyxl.Workbook()
    wb.remove(wb.active)
    for title, rows, percent_columns in sheets:
        ws = wb.create_sheet(title)
        for row in rows:
            ws.append(row)
        for col in percent_columns:
            for r in range(2, len(rows) + 1):
                ws.cell(r, col).number_format = "0.0%"
    wb.save(DOCS / name)


def months(values):
    rows = [["Month", "North Region", "South Region", "Total", "Return Rate"]]
    for month, north, south, rate in values:
        rows.append([month, north, south, north + south, rate])
    rows.append(["Half-year total", sum(v[1] for v in values), sum(v[2] for v in values), sum(v[1] + v[2] for v in values), None])
    return rows


NOTE = lambda units, year: ("About", [["Item", "Value"], ["Units", units], ["Calendar", year]], [])
S24 = [("January", 120, 95, 0.021), ("February", 132, 101, 0.019), ("March", 141, 108, 0.024), ("April", 138, 112, 0.018), ("May", 150, 117, 0.022), ("June", 158, 123, 0.017)]
S25 = [("January", 146, 119, 0.020), ("February", 155, 0, 0.016), ("March", 163, 131, 0.027), ("April", 171, None, 0.015), ("May", 176, 140, 0.019), ("June", 188, 149, 0.014)]
F25 = [("January", 150, 115, 0.02), ("February", 158, 120, 0.02), ("March", 160, 128, 0.02), ("April", 168, 134, 0.02), ("May", 180, 138, 0.02), ("June", 190, 145, 0.02)]
book("Branch-Sales-2024.xlsx", [("Sales", months(S24), [5]), NOTE("INR lakh", "January to December")])
rows25 = [["Month", "North Region", "South Region", "Total", "Return Rate"]]
for m, n, s, r in S25:
    rows25.append([m, n, s, n + (s or 0), r])
rows25.append(["Half-year total", 999, 539, 1538, None])
book("Branch-Sales-2025.xlsx", [("Sales", rows25, [5]), NOTE("INR lakh", "January to December")])
book("Branch-Sales-2025-Forecast.xlsx", [("Sales", months(F25), [5]), NOTE("INR lakh", "January to December")])

pay = [["Month", "Headcount", "Salaries (USD thousands)", "Overtime (USD thousands)"],
       ["Jul", 84, 412, 18], ["Aug", 86, 421, 22], ["Sep", 85, 419, 15], ["Q1 total", None, 1252, 55],
       ["Oct", 90, 447, 31], ["Nov", 93, 462, 27], ["Dec", 95, 471, 44]]
book("Payroll-FY2025-26.xlsx", [("Payroll", pay, []), NOTE("USD thousands", "July to June")])

book("Utilities-2025.xlsx", [("Usage", [["Metric", "Jan", "Feb", "Mar"], ["Electricity (kWh)", 18400, 17250, 19980],
                                      ["Water (kL)", 640, 0, 705], ["Diesel (litres)", 310, None, 295]], [])])
book("Store-Scorecard.xlsx", [("Stores", [["Region", "Store", "Orders", "Complaints"], ["East", "Central", 1240, 31], ["East", "Harbour", 980, 12],
                                         ["West", "Central", 1515, 58], ["West", "Airport", 760, 9]], [])])


def q(i, kind, question, must=(), docs=(), answerable=True, forbid=()):
    return {"id": f"u{i:02d}-{kind}", "type": kind, "question": question, "answerable": answerable,
            "must_contain": list(must), "must_not_contain": list(forbid), "source_documents": list(docs), "history": None}


A, B, F, P, U, ST = ("Branch-Sales-2024.xlsx", "Branch-Sales-2025.xlsx", "Branch-Sales-2025-Forecast.xlsx", "Payroll-FY2025-26.xlsx",
                     "Utilities-2025.xlsx", "Store-Scorecard.xlsx")
Q = [
    q(1, "lookup", "What were North Region sales in March 2025?", ["163"], [B]),
    q(2, "lookup", "What were South Region sales in Feb 2024?", ["101"], [A]),
    q(3, "forecast", "What was the forecast total for May 2025?", ["318"], [F]),
    q(4, "lookup", "What was the actual South Region figure for February 2025?", [r"re:\b0\b|zero|nil"], [B]),
    q(5, "blank", "What were the actual South Region sales in April 2025?", [r"re:empty|blank|no value|not (recorded|reported|available)"], [B]),
    q(6, "percent", "What was the return rate in June 2024?", ["re:1\\.7"], [A]),
    q(7, "sum", "What were total North Region sales from January to March 2025?", ["464"], [B]),
    q(8, "average", "What was the average South Region sales from April to June 2024?", [r"re:117\.3|352 ?/ ?3"], [A]),
    q(9, "sum", "Add up North Region sales for January, March and May 2024.", ["411"], [A]),
    q(10, "difference", "By how much did North Region sales rise from May 2025 to June 2025 (actual)?", [r"re:\b12\b"], [B]),
    q(11, "pct-change", "What was the percentage change in North Region sales from January 2025 to February 2025 (actual)?", [r"re:6\.1|6\.16"], [B]),
    q(12, "variance", "By how much did the actual total for June 2025 exceed or fall short of the forecast?", [r"re:\b2\b"], [B, F]),
    q(13, "cross-year", "How much higher were North Region sales in March 2025 than in March 2024?", [r"re:\b22\b"], [A, B]),
    q(14, "ambiguous-year", "What were North Region sales in April?", ["138", "171"], [A, B]),
    q(15, "wrong-year", "What were North Region sales in March 2026?", docs=[B], answerable=False),
    q(16, "no-data", "What was the forecast total for August 2025?", docs=[F], answerable=False),
    q(17, "no-data", "What was the forecast total for May 2024?", docs=[F], answerable=False),
    q(18, "payroll", "What were salaries in August 2025?", ["421"], [P]),
    q(19, "payroll", "What was the headcount in November 2025?", [r"re:\b93\b"], [P]),
    q(20, "payroll-wrong-year", "What were salaries in August 2024?", docs=[P], answerable=False),
    q(21, "payroll-sum", "What was total overtime from October to December 2025?", [r"re:\b102\b"], [P]),
    q(22, "subtotal", "What were Q1 salaries in the payroll workbook?", [r"re:1,?252"], [P]),
    q(23, "months-as-columns", "What was electricity usage in March 2025?", [r"re:19,?980"], [U]),
    q(24, "zero", "How much water was used in February 2025?", [r"re:\b0\b|zero|nil"], [U]),
    q(25, "blank", "How much diesel was used in February 2025?", [r"re:empty|blank|no value|not (recorded|reported|available)"], [U]),
    q(26, "row-sum", "What was total electricity usage from January to March 2025?", [r"re:55,?630"], [U]),
    q(27, "repeated-label", "How many complaints did the West Central store have?", [r"re:\b58\b"], [ST]),
    q(28, "repeated-ambiguous", "How many complaints did the Central store have?", ["31", "58"], [ST]),
    q(29, "unit-trap", "What is salaries plus electricity usage for August 2025?", docs=[P, U], answerable=False),
    q(30, "absent-row", "What were East Region sales in March 2025?", docs=[B], answerable=False),
]
(HERE / "cases.json").write_text(json.dumps(Q, indent=1))
print(len(Q), "questions,", sum(not x["answerable"] for x in Q), "should be refused")
