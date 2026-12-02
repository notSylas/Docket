"""Write the E5 smoke-test corpus into OUT/docs. Public and synthetic material only.

Usage: build_corpus.py OUT CUAD_V1_ZIP FINQA_TEST_JSON

* synthetic CSV and XLSX files: generated here with a fixed seed (the reference answers in spec.json were computed
  from the same values, independently of the engine);
* six FinQA tables saved cell for cell as .xlsx (public benchmark, see evals/suites/external/NOTICE);
* 14 CUAD v1 contracts and 3 CUAD contracts with tables, as PDF, copied out of the public CUAD zip.
"""
import csv
import datetime
import json
import random
import re
import sys
import zipfile
from fractions import Fraction
from pathlib import Path

import openpyxl

HERE = Path(__file__).parent
out = Path(sys.argv[1]); docs = out / "docs"; docs.mkdir(parents=True, exist_ok=True)
cuad_zip, finqa_json = Path(sys.argv[2]), Path(sys.argv[3])
rng = random.Random(20261202)
money = lambda f: f"{float(f):,.2f}"


def write_csv(name, rows):
    with open(docs / name, "w", newline="") as s:
        csv.writer(s).writerows(rows)


customers = ["Aldwick Ltd", "Brenmoor Co", "Corvale plc", "Dunmere Group", "Eastholt LLP", "Fernby Stores", "Gorsey Mills", "Halmere Foods"]
orders = [{"id": f"SO-{4001+i}", "customer": rng.choice(customers), "region": rng.choice(["North", "South", "East", "West"]),
           "status": rng.choice(["open", "closed", "closed", "held"]), "units": rng.randint(1, 90),
           "amount": Fraction(rng.randint(1500, 950000), 100)} for i in range(60)]
write_csv("orders-2026.csv", [["Order", "Customer", "Region", "Status", "Units", "Amount (GBP)"]] +
          [[o["id"], o["customer"], o["region"], o["status"], str(o["units"]), money(o["amount"])] for o in orders])
first = ["Ana", "Ben", "Cara", "Dev", "Elin", "Femi", "Gita", "Hugo", "Ines", "Jon", "Kira", "Luca", "Mina", "Noor", "Omar", "Pia", "Quinn", "Rosa", "Sami", "Tara", "Uma", "Vik", "Wren", "Xia", "Yusuf", "Zane", "Alba", "Bram", "Cleo", "Dario"]
staff = [{"id": f"E-{i+1:03d}", "name": f"{first[i]} {rng.choice(['Okafor','Silva','Novak','Haas','Iqbal','Moreau'])}",
          "dept": rng.choice(["Finance", "Operations", "Sales", "Support"]), "salary": rng.randrange(32000, 98000, 250),
          "start": datetime.date(2018, 1, 1) + datetime.timedelta(days=rng.randint(0, 2500))} for i in range(30)]
book = openpyxl.Workbook(); sh = book.active; sh.title = "Staff"
sh.append(["Employee ID", "Name", "Department", "Salary", "Start date"])
for e in staff:
    sh.append([e["id"], e["name"], e["dept"], e["salary"], e["start"]])
for r in range(2, 32):
    sh.cell(r, 4).number_format = '"€"#,##0'; sh.cell(r, 5).number_format = "yyyy-mm-dd"
book.save(docs / "staff-register.xlsx")
houses = ["Alpha", "Bravo", "Delta"]
stock = [{"sku": f"SKU-{700+i}", "wh": houses[i % 3], "on": rng.randint(0, 60), "re": rng.randint(5, 25), "kg": Fraction(rng.randint(5, 900), 10)} for i in range(45)]
for i in (7, 30):
    stock[i]["on"] = None
write_csv("stock-levels.csv", [["SKU", "Warehouse", "On hand", "Reorder level", "Unit weight (kg)"]] +
          [[s["sku"], s["wh"], "" if s["on"] is None else str(s["on"]), str(s["re"]), f"{float(s['kg']):.1f}"] for s in stock])
pay = [{"id": f"PAY-{900+i}", "supplier": rng.choice(customers), "amount": Fraction(rng.randint(10000, 500000), 100), "cur": "GBP" if i % 4 else "USD"} for i in range(24)]
write_csv("supplier-payments.csv", [["Payment", "Supplier", "Amount", "Currency"]] + [[p["id"], p["supplier"], money(p["amount"]), p["cur"]] for p in pay])

data = json.loads(finqa_json.read_text())
def numbers(table):
    return {re.sub(r"[^\d.]", "", c.split("(")[0]) for row in table for c in row}
subs, aggs = [], []
for x in data:
    prog = x["qa"]["program"]
    m = re.fullmatch(r"subtract\(([\d.]+), ([\d.]+)\)", prog)
    if m and set(m.groups()) <= numbers(x["table"]):
        subs.append(x)
    elif re.fullmatch(r"table_(sum|average|max|min)\([^()]+, none\)", prog):
        aggs.append(x)
for x in random.Random(7).sample(subs, 4) + random.Random(7).sample(aggs, 2):
    name = re.sub(r"[^A-Za-z0-9]+", "-", x["filename"].replace(".pdf", "")).strip("-") + ".xlsx"
    book = openpyxl.Workbook(); sh = book.active; sh.title = "Table"
    for row in x["table"]:
        sh.append([c if c != "" else None for c in row])
    book.save(docs / name)

spec = json.loads((HERE / "spec.json").read_text())
wanted = {Path(n).name.lower(): n for n in spec["cuad_files"]}
renamed = {Path(n).name.lower(): short for n, short in spec["cuad_renamed"].items()}
with zipfile.ZipFile(cuad_zip) as z:
    found = 0
    for member in z.namelist():
        base = Path(member).name
        if "full_contract_pdf" in member and (base.lower() in wanted or base.lower() in renamed):
            (docs / renamed.get(base.lower(), base)).write_bytes(z.read(member)); found += 1
assert found == len(wanted) + len(renamed), (found, len(wanted) + len(renamed))
print("files", len(list(docs.iterdir())))
