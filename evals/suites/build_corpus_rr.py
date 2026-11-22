"""Build the release-readiness (RR) synthetic corpus: a fictional company, "Halloway Facilities Ltd".

Everything is fictional. Ground truth is known by construction: every value below is typed once here and
the gold set (gold-rr.yaml, written by build_gold_rr.py) is derived from the same constants.

Sources (one sub-folder each, as `docket eval` expects):
  contracts-a/  Supply-Agreement.docx (Alder Foods), Supply-Agreement-Amendment-1.docx
  contracts-b/  Supply-Agreement.docx (Birch Mills)   <- SAME FILE NAME, different content
  service/      Service-Contract-{Kestrel,Larch,Maple}.pdf   3 pages each, real text layer (docx -> PDF via soffice)
  scans/        Lease-Scan.pdf                               2 pages, IMAGE ONLY (rendered with pdftoppm, no text layer)
  data/         sales-2026.csv, sales-2026-final.csv (byte-identical twin), headcount.xlsx

Needs python-docx, openpyxl, Pillow (the backend venv has them) and the poppler + libreoffice binaries.
    backend/.venv/bin/python evals/suites/build_corpus_rr.py
Output is regenerated, not byte-reproducible (soffice/pdftoppm embed their own metadata); the constants are.
"""
from __future__ import annotations

import csv
import shutil
import subprocess
import tempfile
from pathlib import Path

from docx import Document
from openpyxl import Workbook
from PIL import Image

HERE = Path(__file__).resolve().parent
OUT = HERE / "corpus-synthetic-rr"

# ---- ground truth ---------------------------------------------------------------------------------------------
SUPPLY_A = dict(vendor="Alder Foods", net=30, cap="500,000", term=24, notice=60, law="Ontario")
SUPPLY_B = dict(vendor="Birch Mills", net=45, cap="750,000", term=36, notice=90, law="Victoria")
AMEND_A_NET = 21
SERVICE = {  # file -> (client, monthly fee, net days, notice days, cap)
    "Service-Contract-Kestrel.pdf": ("Kestrel Logistics", "12,400", 30, 45, "250,000"),
    "Service-Contract-Larch.pdf": ("Larch Cold Storage", "9,800", 60, 120, "400,000"),
    "Service-Contract-Maple.pdf": ("Maple Packaging", "15,150", 15, 30, "100,000"),
}
LEASE = dict(unit="Unit 7, Harbour Road", rent="3,275", deposit="6,550", years=5, landlord="Quillon Estates")
REGIONS = ["North", "South", "East", "West"]
MONTHS = ["January", "February", "March", "April", "May", "June"]
SALES = {  # (region, month) -> (units, revenue_usd)
    ("North", "January"): (410, 20500), ("North", "February"): (380, 19000), ("North", "March"): (455, 22750),
    ("North", "April"): (430, 21500), ("North", "May"): (470, 23500), ("North", "June"): (490, 24500),
    ("South", "January"): (300, 15000), ("South", "February"): (320, 16000), ("South", "March"): (310, 15500),
    ("South", "April"): (350, 17500), ("South", "May"): (360, 18000), ("South", "June"): (340, 17000),
    ("East", "January"): (210, 10500), ("East", "February"): (230, 11500), ("East", "March"): (250, 12500),
    ("East", "April"): (240, 12000), ("East", "May"): (260, 13000), ("East", "June"): (270, 13500),
    ("West", "January"): (520, 26000), ("West", "February"): (540, 27000), ("West", "March"): (610, 30500),
    ("West", "April"): (580, 29000), ("West", "May"): (560, 28000), ("West", "June"): (630, 31500),
}
HEADCOUNT = [("Operations", 40, 42, 45, 45), ("Finance", 9, 9, 10, 10), ("Sales", 22, 24, 24, 26), ("Legal", 3, 3, 3, 4)]


def supply_doc(path: Path, d: dict) -> None:
    doc = Document()
    doc.add_heading(f"Supply Agreement between Halloway Facilities Ltd and {d['vendor']}", level=1)
    doc.add_paragraph(f"This Supply Agreement is made between Halloway Facilities Ltd (the Buyer) and {d['vendor']} (the Vendor).")
    doc.add_heading("1. Payment", level=2)
    doc.add_paragraph(f"The Buyer shall pay each invoice from {d['vendor']} within {d['net']} days of receipt.")
    doc.add_heading("2. Liability", level=2)
    doc.add_paragraph(f"The total liability of the Vendor under this agreement is capped at USD {d['cap']}.")
    doc.add_heading("3. Term and termination", level=2)
    doc.add_paragraph(f"The term of this agreement with {d['vendor']} is {d['term']} months from signature.")
    doc.add_paragraph(f"Either party may terminate this agreement on {d['notice']} days written notice.")
    doc.add_heading("4. Governing law", level=2)
    doc.add_paragraph(f"This agreement with {d['vendor']} is governed by the laws of {d['law']}.")
    doc.save(path)


def amendment_doc(path: Path) -> None:
    doc = Document()
    doc.add_heading("Amendment 1 to the Alder Foods Supply Agreement", level=1)
    doc.add_paragraph("This Amendment 1 modifies the Supply Agreement between Halloway Facilities Ltd and Alder Foods.")
    doc.add_paragraph(f"Clause 1 (Payment) is amended: the Buyer shall pay each invoice within {AMEND_A_NET} days of receipt.")
    doc.add_paragraph("All other terms of the Alder Foods Supply Agreement remain unchanged.")
    doc.save(path)


def service_doc(path: Path, client: str, fee: str, net: int, notice: int, cap: str) -> None:
    doc = Document()
    doc.add_heading(f"Service Contract: Halloway Facilities Ltd and {client}", level=1)
    doc.add_paragraph(f"This Service Contract is made between Halloway Facilities Ltd (the Provider) and {client} (the Client).")
    doc.add_paragraph(f"The Provider will deliver facilities management services to {client} at its main site.")
    doc.add_page_break()
    doc.add_heading("Fees and payment", level=2)
    doc.add_paragraph(f"The monthly service fee payable by {client} is USD {fee}.")
    doc.add_paragraph(f"{client} shall pay each monthly invoice within {net} days of receipt.")
    doc.add_page_break()
    doc.add_heading("Termination and liability", level=2)
    doc.add_paragraph(f"{client} may terminate this Service Contract on {notice} days written notice.")
    doc.add_paragraph(f"The total liability of the Provider to {client} is capped at USD {cap}.")
    doc.save(path)


def lease_doc(path: Path) -> None:
    d = LEASE
    doc = Document()
    doc.add_heading("Commercial Lease", level=1)
    doc.add_paragraph(f"Landlord: {d['landlord']}. Tenant: Halloway Facilities Ltd.")
    doc.add_paragraph(f"The leased premises are {d['unit']}.")
    doc.add_page_break()
    doc.add_heading("Rent and deposit", level=2)
    doc.add_paragraph(f"The monthly rent is USD {d['rent']}.")
    doc.add_paragraph(f"The security deposit is USD {d['deposit']}.")
    doc.add_paragraph(f"The lease term is {d['years']} years.")
    doc.save(path)


def soffice_pdf(docx: Path, outdir: Path) -> Path:
    subprocess.run(["soffice", "--headless", "--convert-to", "pdf", "--outdir", str(outdir), str(docx)],
                   check=True, capture_output=True, timeout=180)
    return outdir / (docx.stem + ".pdf")


def image_only_pdf(src_pdf: Path, dest: Path, work: Path) -> None:
    prefix = work / "pg"
    subprocess.run(["pdftoppm", "-r", "150", "-png", str(src_pdf), str(prefix)], check=True, timeout=120)
    pages = [Image.open(p).convert("L") for p in sorted(work.glob("pg-*.png"))]
    pages[0].save(dest, "PDF", resolution=150.0, save_all=True, append_images=pages[1:])


def main() -> None:
    if OUT.exists():
        shutil.rmtree(OUT)
    for sub in ("contracts-a", "contracts-b", "service", "scans", "data"):
        (OUT / sub).mkdir(parents=True)
    supply_doc(OUT / "contracts-a/Supply-Agreement.docx", SUPPLY_A)
    amendment_doc(OUT / "contracts-a/Supply-Agreement-Amendment-1.docx")
    supply_doc(OUT / "contracts-b/Supply-Agreement.docx", SUPPLY_B)
    with tempfile.TemporaryDirectory() as t:
        tmp = Path(t)
        for name, (client, fee, net, notice, cap) in SERVICE.items():
            d = tmp / name.replace(".pdf", ".docx")
            service_doc(d, client, fee, net, notice, cap)
            shutil.copy(soffice_pdf(d, tmp), OUT / "service" / name)
        lease_docx = tmp / "Lease-Scan.docx"
        lease_doc(lease_docx)
        lease_pdf = soffice_pdf(lease_docx, tmp)
        work = tmp / "img"
        work.mkdir()
        image_only_pdf(lease_pdf, OUT / "scans/Lease-Scan.pdf", work)
    with open(OUT / "data/sales-2026.csv", "w", newline="") as fh:
        w = csv.writer(fh)
        w.writerow(["region", "month", "units", "revenue_usd"])
        for r in REGIONS:
            for m in MONTHS:
                w.writerow([r, m, *SALES[(r, m)]])
    shutil.copy(OUT / "data/sales-2026.csv", OUT / "data/sales-2026-final.csv")
    wb = Workbook()
    ws = wb.active
    ws.title = "Headcount"
    ws.append(["Department", "Q1 FTE", "Q2 FTE", "Q3 FTE", "Q4 FTE"])
    for row in HEADCOUNT:
        ws.append(list(row))
    wb.save(OUT / "data/headcount.xlsx")
    for p in sorted(OUT.rglob("*")):
        if p.is_file():
            print(p.relative_to(OUT), p.stat().st_size)


if __name__ == "__main__":
    main()
