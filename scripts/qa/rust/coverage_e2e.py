#!/usr/bin/env python3
"""Factual, numerical, temporal and cross-document questions over the same indexed files, asked of the Python path and of
the native one. Scratch folders, the Python import process, and a scripted model that is handed the correct table plan for
each question: what differs between the two runs is retrieval, planning, execution and publication, not the model.

    DOCKET_TEST_DOCKETD=... agent/python/.venv/bin/python scripts/qa/rust/coverage_e2e.py [--keep DIR]
"""
import argparse, json, pathlib, re, shutil, sys, tempfile

import openpyxl

import e2e
import scripted_model
from tests.isolation import development_docketd

TEXTS = {
    "access-policy.txt": "Access policy.\n\nVisitor badge records are retained for 30 days.\n",
    "archive-policy.txt": "Archive policy.\n\nArchived badge records are retained for 90 days.\n",
    "monthly_sales.csv": "Month,Sales (USD)\nJanuary,1200\nFebruary,950\nMarch,1410\n",
}
SHEETS = {
    "stock-levels.xlsx": ([["Item", "Quantity"], ["Kettle", 12], ["Toaster", 30], ["Blender", 8]], None),
    # amounts printed in thousands by the number format: neither the headings nor the values say so
    "rent-roll.xlsx": ([["Tenant", "Rent"], ["Harbour", 455000], ["Riverside", 640000]], "#,##0,"),
}


def value(column, wanted):
    return {"column": column, "op": "eq", "value": wanted}


# name: (question, a figure or words the native answer must hold, or None when it must abstain; the table plan a correct
# model would give)
CASES = {
    "temporal": ("What were the Sales in March?", "1,410",
                 ("monthly_sales.csv", {"operation": "lookup", "filters": [value("Month", "March")],
                                        "columns": ["Sales (USD)"]})),
    "temporal_range": ("What were the total Sales from January to March?", "3,560",
                       ("monthly_sales.csv", {"operation": "sum", "column": "Sales (USD)"})),
    "numerical": ("What is the average Sales?", "1,186",
                  ("monthly_sales.csv", {"operation": "average", "column": "Sales (USD)"})),
    "spreadsheet": ("What is the total Quantity?", "50",
                    ("stock-levels.xlsx", {"operation": "sum", "column": "Quantity"})),
    "scaled_spreadsheet": ("What is the total Rent?", None,
                           ("rent-roll.xlsx", {"operation": "sum", "column": "Rent"})),
    "factual": ("How long are visitor badge records retained?", "30 days", None),
    "cross_document": ("How long do access-policy.txt and archive-policy.txt retain badge records?", "90 days", None),
    "text_beside_a_table": ("What was the North region revenue?", "1,100", None),
}


def model():
    plain = scripted_model.scripted_answer

    def answer(prompt):
        for question, _, plan in CASES.values():
            if plan and question in prompt and re.search(r"(?m)^T1: file ", prompt):
                alias = re.search(rf'(?m)^(T\d+): file "{re.escape(plan[0])}"', prompt)
                return json.dumps({**plan[1], "table": alias[1]} if alias else {"operation": "none"})
        labels = dict(re.findall(r"\[((access|archive)-policy\.txt #\w+)\]", prompt)[::-1])
        if "retain badge records" in prompt and len(set(labels.values())) == 2:
            by_file = {v: k for k, v in labels.items()}
            return (f"Visitor badge records are retained for 30 days. [{by_file['access']}]\n"
                    f"Archived badge records are retained for 90 days. [{by_file['archive']}]")
        return plain(prompt)

    scripted_model.scripted_answer = answer
    return scripted_model.Server(upstream=None)


def write_files(base):
    for name, text in TEXTS.items():
        (base / name).write_text(text)
    for name, (rows, number_format) in SHEETS.items():
        book = openpyxl.Workbook()
        sheet = book.active
        for row in rows:
            sheet.append(row)
        if number_format:
            for row in sheet.iter_rows(min_row=2, min_col=2):
                row[0].number_format = number_format
        book.save(base / name)


def load(service):
    names = ["orders.csv", "regions.txt", *TEXTS, *SHEETS]
    code, body = service.daemon.request("POST", "/v1/imports", {"paths": [str(service.base / n) for n in names]})
    assert code in (200, 202), body
    imported = service.until("the import did not finish", lambda: (
        state := service.daemon.request("GET", f"/v1/imports/{body['import_id']}")[1])["state"] in
        ("succeeded", "partial", "failed") and state)
    assert imported["state"] == "succeeded", imported


def run(execution, base, binary):
    stand_in = model()
    try:
        service = e2e.Service(base, binary, "python", stand_in, pass_through=False)
        write_files(base)
        service.env.update(DOCKET_QUERY_EXECUTION=execution, DOCKET_QUERY_MODEL_ADDR=stand_in.url.removeprefix("http://"))
        answers = {}
        with service:
            load(service)
            for name, (question, expected, _) in CASES.items():
                result = service.daemon.ask(question).result or {}
                text = result.get("answer") or ""
                answers[name] = {
                    "abstained": result.get("abstained"),
                    # Python prints a looked-up cell without digit grouping
                    "expected_present": bool(expected) and expected.replace(",", "") in text.replace(",", ""),
                    "files": sorted({c.get("source_display_name", "") for c in result.get("citations") or []}),
                    "answer": text[:200],
                }
        return answers
    finally:
        stand_in.close()


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", help="keep the scratch folders here")
    args = parser.parse_args()
    binary = development_docketd()
    if binary is None:
        print("no usable development build", file=sys.stderr)
        return 2
    base = pathlib.Path(args.keep or tempfile.mkdtemp(prefix="dk-coverage-"))
    report = {}
    for execution in ("python", "rust"):
        (base / execution).mkdir(parents=True, exist_ok=True)
        report[execution] = run(execution, base / execution, binary)
    print(json.dumps(report, indent=1))
    failed = [name for name, (_, expected, _) in CASES.items()
              if (answer := report["rust"][name])["abstained"] is not (expected is None)
              or (expected is not None and not answer["expected_present"])]
    print(f"FAIL: {', '.join(failed)}" if failed else "PASS", file=sys.stderr)
    if not args.keep and not failed:
        shutil.rmtree(base, ignore_errors=True)
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
