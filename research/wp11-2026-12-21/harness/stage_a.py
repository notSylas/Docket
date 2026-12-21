"""Stage A: does the stored representation carry the facts, units, periods and identities each question needs?
Every value below is computed from stored cells with plain Python, not through the validator or the execution engine."""
from ctx import *
import re
from decimal import Decimal
setup(); ctx, svc, scope = build(); eng, allowed, recs, byname = tables_engine(ctx)
def num(s):
    s=re.sub(r"[,$¥€£\s]|USD|JPY","",str(s)); 
    try: return Decimal(s)
    except Exception: return None
def table(name, i=0):
    t=recs[byname[name]]['tables'][i]; cols=[c['name'] for c in t['columns']]
    rows=[{cols[c['column']]:c['value'] for c in r['cells']} for r in t['rows']]
    return cols, rows, t
out={}
def put(i, **kw): out[i]=kw
# a018
c,r,_=table('Kestrel_Solar_Output.csv'); row=[x for x in r if x['Site']=='Dunmore Flats' and x['Period']=='2025-06']
put('a018', expected='3714 MWh', stored=[x['Energy_MWh'] for x in row], rows_matching=len(row), columns=c, period_cell_form="ISO text 'YYYY-MM'", ok=len(row)==1 and num(row[0]['Energy_MWh'])==3714)
aug=[x for x in r if x['Period']=='2025-08']; best=max(aug,key=lambda x:num(x['Capacity_factor_pct']))
put('a019', expected='Kestrel Ridge (25.3%)', stored=f"{best['Site']} {best['Capacity_factor_pct']}", rows_for_period=len(aug), ok=best['Site']=='Kestrel Ridge')
sp=[x for x in r if x['Site']=='Salt Pan' and x['Period'].startswith('2025')]; s=sum(num(x['Energy_MWh']) for x in sp)
put('a038', expected='33,579', stored=str(s), rows=len(sp), ok=s==33579, note="12 monthly rows; a year is not a stored value, it is a prefix of 'YYYY-MM' text")
mon={}
for x in r: mon[x['Period']]=mon.get(x['Period'],0)+num(x['Energy_MWh'])
top=max(mon,key=mon.get); put('a073', expected='July (13599 MWh)', stored=f"{top} {mon[top]}", ok=top=='2025-07' and mon[top]==13599)
c,r,_=table('Meridian_Sales_2024.csv'); q12=[x for x in r if x['Region']=='Americas' and x['Quarter'] in ('Q1','Q2') ]
put('a049', expected='1,555,050', stored=str(sum(num(x['Revenue (USD)']) for x in q12)), rows=len(q12), quarter_values=sorted({x['Quarter'] for x in r}), ok=sum(num(x['Revenue (USD)']) for x in q12)==1555050)
t24=sum(num(x['Revenue (USD)']) for x in r); c3,r3,_=table('Meridian_Sales_2023.csv'); t23=sum(num(x['Revenue (USD)']) for x in r3)
put('a058', expected='10,496,500', stored=str(t24), rows=len(r), ok=t24==10496500, note="file name carries the year; no column holds it")
pc=(t24-t23)/t23*100; put('a059', expected='5.9%', stored=f"{t23} -> {t24} = {pc:.2f}%", ok=abs(pc-Decimal('5.94'))<Decimal('0.1'), note="the two years exist only as two files; the year is in the file name, not in a cell")
c,r,_=table('Port_Calder_Container_Throughput.csv'); y={}
for x in r: y[x['Year']]=y.get(x['Year'],0)+num(x['TEU'])
put('a072', expected='-13.0%', stored=f"{y} -> {(y['2025']-y['2024'])/y['2024']*100:.2f}%", ok=abs((y['2025']-y['2024'])/y['2024']*100+Decimal('12.98'))<Decimal('0.1'), note="Year is a column here")
c,r,t=table('Mercy_Valley_Ward_Statistics_2025.xlsx'); w=[x for x in r if not x['Ward'].lower().startswith('all')]
q1=sum(num(x['Q1 (Jan-Mar)']) for x in w); q4=sum(num(x['Q4 (Oct-Dec)']) for x in w)
put('a075', expected='-360', stored=f"Q1 {q1} Q4 {q4} diff {q4-q1}", wards=[x['Ward'] for x in r], ok=q4-q1==-360, note="a total row 'All wards' is stored as an ordinary row; summing columns without excluding it double counts")
c,r,t=table('Sakura_Institute_Project_Mirai_Budget.pdf'); 
put('a078', expected='JPY 284.5 million', columns=c, rows=[list(x.values()) for x in r], header_in_data_row=r[0], ok=None, note="stored column names are 'Column 1..4'; the real headers are the first data row; units statement location to be checked")
c,r,t=table('Aerolite_Annual_Report_2025.docx',1); eu=[x for x in r if x['Region'] in ('Europe','Asia-Pacific')]
put('a085', expected='37.3 million', stored=[list(x.values()) for x in eu], columns=c, ok=len(eu)==2 and sum(num(x['Passengers 2025']) for x in eu)==Decimal('37.3'), note="a docx table is stored as a structured table; the unit 'millions' is outside the table")
c,r,t=table('Larkspur_Summit_Budget_Memo.docx'); put('a097', expected='$67,300', stored=[list(x.values()) for x in r], columns=c, ok=None, note="table total is stored; the 'venue increase' of 8,000 is prose elsewhere in the memo")
json.dump(out, open('stage_a.json','w'), indent=1, default=str)
for k,v in sorted(out.items()): print(k, 'OK' if v.get('ok') else ('?' if v.get('ok') is None else 'MISMATCH'), '|', v['expected'], '|', str(v.get('stored',''))[:90])
