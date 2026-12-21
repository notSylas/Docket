"""Builds the fresh synthetic screening corpus (scratch only). Invoked once; output hashed in FREEZE.json."""
import sys,csv
from pathlib import Path
out=Path(sys.argv[1]);main=out/'main';review=out/'review';restricted=out/'restricted'
for d in (main,review,restricted):d.mkdir(parents=True,exist_ok=True)
def w(p,rows):
    with open(p,'w',newline='') as f:csv.writer(f).writerows(rows)
import openpyxl
wb=openpyxl.Workbook();ws=wb.active;ws.title='Sales'
ws.append(['Month','Units Sold','Revenue (USD)','Returns (USD)','Return Rate (%)'])
for r in [('January',120,18400.00,920.00,5.0),('February',135,20250.00,810.00,4.0),('March',150,22500.00,1125.00,5.0),
          ('April',110,16500.00,660.00,4.0),('May',160,24000.00,1200.00,5.0),('June',175,26250.00,1050.00,4.0)]:ws.append(list(r))
wb.save(main/'Quarterly-Sales-2025.xlsx')
w(main/'Online-Sales-2025.csv',[['Month','Revenue (USD)'],['May','8700'],['June','9100']])
w(main/'Retail-Sales-2025.csv',[['Month','Revenue (USD)'],['May','12400'],['June','14300']])
w(main/'Budget-2025.csv',[['Month','Actual (USD)','Budget (USD)'],['April','15800','16000'],['May','23100','22000'],['June','25000','26000']])
w(main/'Staff-Roster.csv',[['Employee','Department','Salary (USD)','Start Date'],
  ['Anil Rao','Logistics','52000','2021-03-15'],['Bina Shah','Logistics','48000','2022-07-01'],['Chetan Iyer','Finance','61000','2020-11-20'],
  ['Deepa Nair','Finance','59000','2023-02-10'],['Esha Verma','Operations','45000','2019-05-05'],['Farid Khan','Operations','47000','2024-01-08']])
w(main/'Shipping-Weights.csv',[['Month','Shipped (kg)','Damaged (g)'],['January','2000','150'],['February','2200','400'],['March','2400','350']])
w(main/'Regional-Costs.csv',[['Region','Q1 Cost (USD thousands)','Q2 Cost (USD thousands)'],['North','12.5','14.0'],['South','9.0','9.5'],['East','7.5','8.0']])
from reportlab.lib.pagesizes import A4
from reportlab.platypus import SimpleDocTemplate,Paragraph,Table,Spacer
from reportlab.lib.styles import getSampleStyleSheet
st=getSampleStyleSheet();doc=SimpleDocTemplate(str(main/'Operations-Manual.pdf'),pagesize=A4)
paras=['Operations Manual - Revision of 2 January 2025',
 '1. Leave. Full-time employees receive 24 days of paid annual leave per calendar year.',
 '2. Resignation. An employee must give 60 days of written notice of resignation.',
 '3. Incident reporting. Any safety incident must be reported to the duty manager within 48 hours.',
 '4. Inspections. Safety inspections take place every March and September.',
 '5. Board decisions. On 14 March 2025 the board approved the relocation of the main warehouse to Pune.',
 '6. Hours. The warehouse opens at 07:30 and closes at 18:00 on working days.',
 '7. Site summary. The Pune warehouse holds up to 1,250 pallets in normal operation.']
flow=[Paragraph(p,st['Normal']) for p in paras]+[Spacer(1,12),Paragraph('Table 1. Warehouse capacity',st['Normal'])]
t=Table([['Site','Capacity (pallets)'],['Pune','1,200'],['Nagpur','800'],['Surat','650']],style=[('GRID',(0,0),(-1,-1),0.5,'black')])
flow.append(t);doc.build(flow)
import docx
d=docx.Document();d.add_heading('Vendor Agreement',1)
for p in ['This Agreement commences on 1 April 2024 and continues for 36 months.','Invoices are payable within 45 days of receipt.',
 'Late payments incur a penalty of 2% per month on the unpaid amount.','Signed by Meera Kulkarni on 9 April 2024.']:d.add_paragraph(p)
d.save(main/'Vendor-Agreement.docx')
d=docx.Document();d.add_heading('HR Memo 2023',1)
d.add_paragraph('Effective 1 July 2023 the notice period for resignation is 30 days.');d.save(main/'HR-Memo-2023.docx')
w(review/'Salary-Review.csv',[['Employee','Proposed Raise (USD)'],['Anil Rao','3000'],['Bina Shah','2500']])
d=docx.Document();d.add_heading('Confidential Board Minutes',1)
d.add_paragraph('The board approved an acquisition price of 4.2 million USD for the Kolhapur depot.');d.save(restricted/'Board-Minutes-Confidential.docx')
print('built',out)
