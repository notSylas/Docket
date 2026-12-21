"""Creates a small, fresh, synthetic document set for trying Docket (PDF, DOCX, CSV, XLSX). Usage: make_sample_docs.py OUTDIR"""
import sys, csv
from pathlib import Path
out = Path(sys.argv[1]); out.mkdir(parents=True, exist_ok=True)
import openpyxl, docx
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer
from reportlab.lib.styles import getSampleStyleSheet
with open(out / "Harbor-Menu-Prices.csv", "w", newline="") as f:
    csv.writer(f).writerows([["Item", "Price (USD)", "Daily Units"], ["Sourdough loaf", "7.50", "40"], ["Rye loaf", "8.25", "22"],
                              ["Cinnamon roll", "4.00", "65"], ["Almond croissant", "5.25", "30"]])
wb = openpyxl.Workbook(); ws = wb.active; ws.title = "Sales"
ws.append(["Month", "Revenue (USD)", "Costs (USD)"])
for r in [("January", 9200, 6100), ("February", 8800, 5900), ("March", 10450, 6500), ("April", 11200, 6800)]: ws.append(list(r))
wb.save(out / "Harbor-Sales-2026.xlsx")
d = docx.Document(); d.add_heading("Harbor Lane Bakery: Supplier Agreement", 1)
for p in ["This agreement is made on 3 February 2026 between Harbor Lane Bakery and Millstone Flour Co.",
          "Millstone Flour Co. will deliver 500 kg of flour every Tuesday.", "Invoices are payable within 21 days of delivery.",
          "Either party may end this agreement with 45 days of written notice."]: d.add_paragraph(p)
d.save(out / "Supplier-Agreement.docx")
doc = SimpleDocTemplate(str(out / "Staff-Handbook.pdf"), pagesize=A4); st = getSampleStyleSheet()
doc.build([Paragraph(t, st["Normal"]) for t in ["Harbor Lane Bakery Staff Handbook",
  "The bakery opens at 6:30 in the morning and closes at 3:00 in the afternoon.",
  "Every employee receives 18 days of paid leave per year.",
  "Ovens must be cleaned at the end of every shift. Any burn injury must be reported to the shift lead within 2 hours."]] )
print("created", *sorted(p.name for p in out.iterdir()))
