import docx, sys
from docx.shared import Pt
d=docx.Document()
d.add_heading("Harbor Annual Report",1); d.add_heading("2. Results",2); d.add_heading("2.1 Revenue (USD thousand)",3)
d.add_paragraph("Table 4: Revenue by region and quarter (USD thousand)")
t=d.add_table(rows=5,cols=5); t.style="Table Grid"
a=t.cell(0,1).merge(t.cell(0,2)); a.text="FY2025"
b=t.cell(0,3).merge(t.cell(0,4)); b.text="FY2026"
t.cell(0,0).merge(t.cell(1,0)).text="Region"
for i,v in enumerate(["H1","H2","H1","H2"]): t.cell(1,i+1).text=v
rows=[("Northern","1,204.5","1,310.0","1,402.2","1,498.9"),("Southern","980.0","1,015.5","1,101.0","1,150.3"),("Total","2,184.5","2,325.5","2,503.2","2,649.2")]
for r,row in enumerate(rows,start=2):
    for c,v in enumerate(row): t.cell(r,c).text=v
d.add_heading("2.2 Margins",3)
d.add_paragraph("Operating margin was 12.5% in FY2026, up 150 bps; headcount rose to 48 FTE.")
d.save(sys.argv[1])
