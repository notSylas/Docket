"""Runs the Python table engine on invented CSV files with hand-written correct plans and records its figures and the
verdict of its plan checks, for `tests/plan_parity.rs`. No model, database or network.

    PYTHONPATH=scripts/alpha:agent/python/src <venv>/python agent/intelligence/core/tests/fixtures/plan_parity/generate.py
"""

from __future__ import annotations

import csv
import io
import json
import tempfile
from decimal import localcontext
from pathlib import Path

from docket.documents.parsing.structure_tabular import extract_csv
from docket.documents.parsing.text_family import TextFamilyParser
from docket.documents.structure.build import assemble
from docket.documents.structure.passages import StoredChunk, link_passages
from docket.intelligence.tables import engine as engine_module
from docket.intelligence.tables import integrity, totals
from docket.intelligence.tables.errors import Refusal
from docket.intelligence.tables.plan import parse_plan
from docket.intelligence.tables.question import check_plan, normalize_plan

HERE = Path(__file__).parent

TABLES = {
    "monthly_sales.csv": [["Month", "Sales (USD)", "Returns (USD)"], ["January", "1,200", "30"], ["February", "950", "12"],
                          ["March", "1,410", "41"], ["April", "990", "8"], ["Total", "4,550", "91"]],
    "branches.csv": [["Branch", "Revenue (USD thousands)", "Headcount"], ["Northgate", "812.5", "14"],
                     ["Riverside", "640.0", "9"], ["Old Town", "1,020.5", "22"], ["Harbour", "455.0", "7"]],
    "energy.csv": [["Site", "Month", "Output (MWh)", "Loss (MWh)"], ["North", "2025-06", "100.5", "1"],
                   ["North", "2025-07", "200.25", "2"], ["South", "2025-06", "150", "3"], ["South", "2025-07", "260.75", "4"]],
    "prices.csv": [["Item", "Price", "Currency"], ["Kettle", "25.00", "GBP"], ["Toaster", "30.00", "GBP"],
                   ["Blender", "40.00", "EUR"]],
    "accounts_2024.csv": [["Line", "FY 2023", "FY 2024"], ["Rent", "1200", "1320"], ["Payroll", "8000", "8400"],
                          ["Travel", "500", "450"]],
    "scores.csv": [["Team", "Points", "Goals Against"], ["Falcons", "42", "18"], ["Otters", "42", "25"],
                   ["Badgers", "31", ""]],
    "shipments.csv": [["Depot", "Gross Weight (kg)", "Net Weight (kg)"], ["East", "540", "500"], ["West", "330", "300"]],
    "quarters.csv": [["Region", "Q1 2025", "Q2 2025"], ["Coast", "210", "260"], ["Inland", "180", "150"]],
}


def f(column, value=None, op="eq", values=None):
    return {"column": column, "op": op, **({"values": values} if values else {"value": value})}


def pair(operation, left, right):
    return {"operation": operation, "left": {"column": left[0], "filters": [f(*left[1])]},
            "right": {"column": right[0], "filters": [f(*right[1])]}}


S, R = "Sales (USD)", "Revenue (USD thousands)"
CASES = [
    ("monthly_sales.csv", "What were the sales in March?", {"operation": "lookup", "filters": [f("Month", "March")], "columns": [S]}),
    ("monthly_sales.csv", "What is the total sales?", {"operation": "sum", "column": S}),
    ("monthly_sales.csv", "What is the average sales?", {"operation": "average", "column": S}),
    ("monthly_sales.csv", "What were the highest sales?", {"operation": "max", "column": S}),
    ("monthly_sales.csv", "What were the lowest returns?", {"operation": "min", "column": "Returns (USD)"}),
    ("monthly_sales.csv", "Which month had the highest sales?", {"operation": "extremum_lookup", "pick": "max", "by": S, "columns": ["Month"]}),
    ("monthly_sales.csv", "Total returns for January and March", {"operation": "sum", "column": "Returns (USD)",
        "filters": [f("Month", op="in", values=["January", "March"])]}),
    ("monthly_sales.csv", "What were the total sales from January to March?", {"operation": "sum", "column": S,
        "filters": [f("Month", op="in", values=["January", "February", "March"])]}),
    ("monthly_sales.csv", "What is the difference between March and February sales?", pair("difference", (S, ("Month", "March")), (S, ("Month", "February")))),
    ("monthly_sales.csv", "How much did sales change from February to March?", pair("difference", (S, ("Month", "March")), (S, ("Month", "February")))),
    ("monthly_sales.csv", "Compare sales in April and February", pair("compare", (S, ("Month", "April")), (S, ("Month", "February")))),
    ("branches.csv", "What was the revenue of Riverside?", {"operation": "lookup", "filters": [f("Branch", "Riverside")], "columns": [R]}),
    ("branches.csv", "What is the total revenue?", {"operation": "sum", "column": R}),
    ("branches.csv", "Which branch has the lowest headcount?", {"operation": "extremum_lookup", "pick": "min", "by": "Headcount", "columns": ["Branch"]}),
    ("branches.csv", "How many branches are there?", {"operation": "count"}),
    ("branches.csv", "What is the average headcount?", {"operation": "average", "column": "Headcount"}),
    ("branches.csv", "What is the difference in revenue between Old Town and Harbour?", pair("difference", (R, ("Branch", "Old Town")), (R, ("Branch", "Harbour")))),
    ("energy.csv", "What was the output for North in July 2025?", {"operation": "lookup", "filters": [f("Site", "North"), f("Month", "2025-07")], "columns": ["Output (MWh)"]}),
    ("energy.csv", "What is the total output for South?", {"operation": "sum", "column": "Output (MWh)", "filters": [f("Site", "South")]}),
    ("energy.csv", "What is the total loss in June 2025?", {"operation": "sum", "column": "Loss (MWh)", "filters": [f("Month", "2025-06")]}),
    ("energy.csv", "What is the average output?", {"operation": "average", "column": "Output (MWh)"}),
    ("prices.csv", "What is the price of the Kettle?", {"operation": "lookup", "filters": [f("Item", "Kettle")], "columns": ["Price"]}),
    ("prices.csv", "What is the total price?", {"operation": "sum", "column": "Price"}),
    ("prices.csv", "What is the total price of the Kettle and the Toaster?", {"operation": "sum", "column": "Price",
        "filters": [f("Item", op="in", values=["Kettle", "Toaster"])]}),
    ("accounts_2024.csv", "What was Payroll in 2024?", {"operation": "lookup", "filters": [f("Line", "Payroll")], "columns": ["FY 2024"]}),
    ("accounts_2024.csv", "How much did Rent increase from 2023 to 2024?", pair("difference", ("FY 2024", ("Line", "Rent")), ("FY 2023", ("Line", "Rent")))),
    ("scores.csv", "Which team has the most points?", {"operation": "extremum_lookup", "pick": "max", "by": "Points", "columns": ["Team"]}),
    ("scores.csv", "What is the total goals against?", {"operation": "sum", "column": "Goals Against"}),
    ("shipments.csv", "What is the total net weight?", {"operation": "sum", "column": "Net Weight (kg)"}),
    ("shipments.csv", "What is the total weight?", None),
    ("quarters.csv", "What was Coast in Q2 2025?", {"operation": "lookup", "filters": [f("Region", "Coast")], "columns": ["Q2 2025"]}),
    ("monthly_sales.csv", "What were the sales in June?", {"operation": "lookup", "filters": [f("Month", "June")], "columns": [S]}),
    ("monthly_sales.csv", "What is the median sales?", None),
    ("monthly_sales.csv", "What are the total sales excluding March?", {"operation": "sum", "column": S,
        "filters": [f("Month", "March", "ne")]}),
    ("monthly_sales.csv", "Which months had sales over 1000?", {"operation": "filter", "filters": [f(S, "1000", "gt")], "columns": ["Month"]}),
]


def context(name: str, rows: list[list[str]], folder: Path):
    path = folder / name
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\n").writerows(rows)
    path.write_text(buffer.getvalue(), encoding="utf-8")
    parsed = TextFamilyParser().parse("src", path)
    identity = {"source_id": "src", "evidence_version_id": "v1", "content_hash": "h", "file_name": name,
                "parser_name": "text", "parser_version": "1"}
    record = assemble(identity, "csv", extract_csv(parsed))
    chunks = [StoredChunk(f"{b.locator['record']}:{b.locator['column']}", i, b.text, b.locator) for i, b in enumerate(parsed.blocks)]
    link_passages(record, chunks)
    return record, {c.chunk_id: c for c in chunks}


def main() -> None:
    engine = engine_module.TableEngine(None, None)
    engine._resolver = type("NoResolver", (), {"resolve_many": lambda self, ids: []})()
    out = []
    with tempfile.TemporaryDirectory() as folder:
        built = {name: context(name, rows, Path(folder)) for name, rows in TABLES.items()}
        for name, question, raw in CASES:
            record, chunks = built[name]
            table = record["tables"][0]
            case = {"file": name, "question": question, "python": None}
            if raw is not None:
                plan = parse_plan({"table": table["id"], **raw})
                ctx = engine_module._Context("v1", record, table, chunks, allowed=("v1",), question=question)
                checked = normalize_plan(plan, question, table)[0]
                try:
                    check_plan(checked, question, record, table)
                    checks = "accepted"
                except Refusal as refusal:
                    checks = refusal.code
                plan = totals.exclude(plan, table)[0]  # as the query path does: printed totals are set aside
                try:
                    with localcontext() as exact:
                        exact.prec = 60
                        result = engine._dispatch(ctx, plan, integrity.structure_problem(record, table))
                    rows = {r["id"]: r["index"] for r in table["rows"]}
                    outcome = {"value": result.value, "rounded": result.rounded, "unit": result.unit,
                               "relation": result.relation, "rows": [rows[i] for i in result.row_ids],
                               "read": [o.original for o in result.operands]}
                except Refusal as refusal:
                    outcome = {"refused": refusal.code}
                case["python"] = {"operation": raw["operation"], "checks": checks, **outcome}
            out.append(case)
    (HERE / "cases.json").write_text(json.dumps({"tables": TABLES, "cases": out}, indent=1) + "\n", encoding="utf-8")


if __name__ == "__main__":
    main()
