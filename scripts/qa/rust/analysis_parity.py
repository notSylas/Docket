#!/usr/bin/env python3
"""`documents.analyze`: the Python worker and the Rust reader over one library imported by the Python import process.

The files are written to a scratch folder with the cases the observations turn on (ordered periods, gaps, repeated rows,
outliers, currencies, negatives, percentages, conditions in prose) and seeded random tables, imported through a scratch
`docketd`, then both sides answer the same requests and the JSON must be equal. No model is asked anything.

    cargo build -p docketd -p docket-knowledge --example library_read --bins
    DOCKET_TEST_DOCKETD=... agent/python/.venv/bin/python scripts/qa/rust/analysis_parity.py BUILD/examples/library_read
"""
import json, pathlib, random, shutil, subprocess, sys, tempfile, types

import docx, openpyxl

import e2e  # the scratch daemon and stand-in model
from tests.isolation import development_docketd

from docket.core.config import Settings
from docket.core.db.engine import get_engine, get_session_factory
from docket.interfaces.worker import build_methods
from docket.knowledge.sources.manager import SourceManager
from docket.knowledge.sources.readiness import ReadinessService

MONTHS = ["January", "February", "March", "April", "May", "June", "July", "August"]
NOTES = """Site notes.

The lease expires on 4 March 2027. Either party may end it with sixty days' written notice. The tenant must keep the
roof in repair unless the damage was caused by storm. If the rent is late, a fee is payable within 7 days!
The budget is 2,400. The budget is 2,400. "Quoted" opening words stay. Staff shall lock the gate.

- Deliveries are scheduled for Monday
- Keys are kept by the Straße office
"""
QUERIES = ["How many days of notice to end the lease?", "total revenue and costs by month", "the Straße office keys",
           "what is it", "Acme units ordered", "Quarterly takings Q3", "gate", "roof repair damage storm"]


def files(folder: pathlib.Path):
    def table(name, header, rows):
        (folder / name).write_text("".join(",".join(f'"{c}"' for c in r) + "\n" for r in [header, *rows]))

    table("monthly-figures.csv", ["Month", "Revenue (USD)", "Costs (USD)", "Margin %", "Note"],
          [["January", "$1,200.50", "900", "12.5%", "a"], ["February", "1,300", "(50)", "13%", ""],
           ["March", "", "1,000", "14%", "c"], ["April", "1,500.00", "1,100", "n/a", "d"],
           ["May", "1,600", "1,150", "15.25%", "e"], ["June", "99,000", "1,200", "16%", "f"],
           ["July", "1,800", "1,250", "17%", "g"]])
    table("orders.csv", ["Company", "Units", "Spend"],
          [["Acme", "120", "10"], ["Beta", "80", "20"], ["ACME", "130", "10"], ["", "5", ""], ["Canto", "45", "-3.5"]])
    table("flat.csv", ["Quarter", "Takings"], [["Q1 2025", "5"], ["Q2 2025", "5"], ["Q3 2025", "5"]])
    table("falling.csv", ["Year", "Income", "Expenses"], [["2023", "0", "0"], ["2024", "-4", "7"], ["2025", "-9", "3"]])
    rng = random.Random(11)
    for n in range(8):
        header = ["Month", *rng.sample(["Sales", "Cost", "Units", "Hours (h)", "Rate"], rng.randint(1, 3))]
        rows = []
        for month in MONTHS[:rng.randint(2, 8)]:
            rows.append([month if rng.random() < 0.9 else rng.choice(MONTHS), *[rng.choice(
                [str(rng.randint(-50, 5000)), f"{rng.randint(1, 99999) / 100}", "", "n/a", f"{rng.randint(1000, 9999):,}",
                 str(rng.randint(90, 110)), str(rng.randint(90, 110))]) for _ in header[1:]]])
        table(f"random-{n}.csv", header, rows)
    book = openpyxl.Workbook()
    sheet = book.active
    sheet.title = "Sales"
    sheet.append(["Month", "Revenue (USD)", "Costs (USD)"])
    for row in [("January", 9200, 6100.5), ("February", 8800, 5900), ("March", 10450, 6500)]:
        sheet.append(list(row))
    book.save(folder / "sales-2026.xlsx")
    paper = docx.Document()
    paper.add_heading("Supplier Agreement", 1)
    paper.add_paragraph("Invoices are payable within 21 days of delivery. Either party may end it with 45 days of notice.")
    grid = paper.add_table(rows=3, cols=2)
    for r, row in enumerate([("Week", "Flour (kg)"), ("Week 1", "500"), ("Week 2", "450")]):
        for c, value in enumerate(row):
            grid.cell(r, c).text = value
    paper.save(folder / "supplier-agreement.docx")
    (folder / "site notes.txt").write_text(NOTES)


def main() -> int:
    reader = pathlib.Path(sys.argv[1]).resolve()
    binary = development_docketd()
    if binary is None:
        print("no usable development build", file=sys.stderr)
        return 2
    base = pathlib.Path(tempfile.mkdtemp(prefix="dk-analysis-parity-"))
    model = e2e.Planner()
    try:
        inputs = base / "inputs"
        inputs.mkdir()
        files(inputs)
        with e2e.Service(base, binary, "python", model, pass_through=False) as service:
            code, body = service.daemon.request("POST", "/v1/imports", {"paths": sorted(map(str, inputs.iterdir()))})
            assert code in (200, 202), body
            imported = service.until("the import did not finish", lambda: (
                state := service.daemon.request("GET", f"/v1/imports/{body['import_id']}")[1])["state"] in
                ("succeeded", "partial", "failed") and state)
            assert imported["state"] == "succeeded", imported
        data = base / "data"
        factory = get_session_factory(get_engine(data / "docket.sqlite3"))
        context = types.SimpleNamespace(settings=Settings(data_dir=data), session_factory=factory,
                                        source_manager=SourceManager(factory), readiness=ReadinessService(factory))
        methods = build_methods(context, None)
        analysed = methods["documents.analyze"]({"mode": "analyze"}, lambda *_: None)["documents"]
        ids = [d["document_id"] for d in analysed]
        asked = [{"mode": "analyze"}, {"mode": "analyze", "ids": ids[:3] + ["doc_unknown"]}]
        asked += [{"mode": "analyze", "ids": [one]} for one in ids]
        asked += [{"mode": "coverage", "query": q} for q in QUERIES]
        asked += [{"mode": "coverage", "query": QUERIES[0], "ids": ids[:2]}]
        rust = subprocess.run([str(reader), str(data)], input="".join(
            json.dumps({"method": "documents.analyze", "params": p}) + "\n" for p in asked),
            capture_output=True, text=True, check=True)
        replies = [json.loads(line) for line in rust.stdout.split("\n") if line]
        assert len(replies) == len(asked), rust.stderr[-2000:]
        different = []
        for params, got in zip(asked, replies):
            want = json.loads(json.dumps(methods["documents.analyze"](params, lambda *_: None)))
            if want != got:
                different.append((params, want, got))
        for params, want, got in different[:3]:
            print(params)
            for a, b in zip(want.get("documents", []), got.get("documents", [])):
                for key in a:
                    if a[key] != b.get(key):
                        print(a["name"], key, "\n python", json.dumps(a[key])[:900], "\n rust  ", json.dumps(b.get(key))[:900])
            if "documents" not in got:
                print(got)
        kinds = {}
        for d in analysed:
            for item in d["items"]:
                kinds[item["kind"]] = kinds.get(item["kind"], 0) + 1
        print(json.dumps({"documents": len(ids), "requests": len(asked), "different": len(different), "items": kinds}))
        return 0 if not different else 1
    finally:
        model.close()
        shutil.rmtree(base, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
