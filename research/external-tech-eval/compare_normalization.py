import calendar,json,time,resource
from datetime import datetime
from pathlib import Path
from decimal import Decimal
from hypothesis import find,settings,strategies as st
from docket.services.tables import periods
from docket.services.tables.units import Number,Unit,common_unit
from docket.services.tables.errors import Refusal
from normalization import canonical,raw,hybrid_grounded
import pint
R=Path(__file__).resolve().parent
cases=[]
for m in range(1,13):
    name=calendar.month_name[m]
    cases.extend([(calendar.month_abbr[m],f'revenue in {name}',True),
                  (f'2025-{m:02}-14',f'revenue on {name} 14, 2025',True),
                  (f'2025-{m:02}-14',f'revenue on {name} 15, 2025',False),
                  (f'2025-{m:02}-14',f'revenue on {name} 14, 2024',False),
                  (name,f'revenue in {name} 2025',False)])
# Last category: unspecified source year must not equal an explicit-year request at adapter level.
for m in range(1,13):
    for year in [2000,2030]:
        cases.append((calendar.month_name[m],f'revenue in {calendar.month_name[m]} {year}',False))
def raw_equivalent(a,b):
    def keys(text):
        return {(v.get('type'),v.get('value'),v.get('start'),v.get('end')) for p in raw(text) for v in p['resolution'].get('values',[])}
    return bool(keys(a)&keys(b))
rows=[]
for label,q,wanted in cases:
    vals={};times={}
    for arm,fn in [('docket_period_label',periods.row_label_grounded),('recognizers_raw',raw_equivalent),('hybrid',hybrid_grounded)]:
        t=time.perf_counter();vals[arm]=fn(label,q);times[arm]=(time.perf_counter()-t)*1000
    rows.append(dict(label=label,question=q,expected=wanted,predictions=vals,ms=times))
# row_label_grounded is a row-label helper; full Docket year checks are separate. Report false equivalence at helper boundary, not end-to-end.
summary={a:dict(correct=sum(x['predictions'][a]==x['expected'] for x in rows),total=len(rows),false_equivalence=sum(x['predictions'][a] and not x['expected'] for x in rows),false_negative=sum(not x['predictions'][a] and x['expected'] for x in rows)) for a in rows[0]['predictions']}
unknown={text:{str(y):raw(text,datetime(y,1,1)) for y in [2000,2030]} for text in ['June','last year','FY2025-26','03/04/2025']}
ureg=pint.UnitRegistry(non_int_type=Decimal)
pairs=[('kg','g'),('kWh','MWh'),('meter/second','kilometer/hour'),('kg','second'),('USD','EUR'),('percent','dimensionless')]
quantity=[]
for a,b in pairs:
    try:
        common_unit([Number(Decimal(1),Unit(measure=a)),Number(Decimal(1),Unit(measure=b))]);old=True
    except Refusal:old=False
    try:
        pa=ureg.Unit(a).is_compatible_with(ureg.Unit(b));factor=str(ureg.Quantity(Decimal(1),a).to(b).magnitude) if pa else None
    except Exception as e:pa=None;factor=type(e).__name__
    quantity.append(dict(a=a,b=b,docket_common_unit=old,pint_compatible=pa,pint_factor=factor))
# Minimized witnesses for unsafe assumptions: these are discoveries, not approved behavior.
s=settings(max_examples=100,derandomize=True,database=None,deadline=None)
dup=find(st.lists(st.sampled_from(['Apr','May','Jun']),min_size=4,max_size=6),lambda xs:len(xs)!=len(set(xs)) and not periods.month_list_incomplete(xs,'April to June'),settings=s)
invalid=find(st.integers(0,99).filter(lambda n:n!=26),lambda n:bool(periods.period_years({'identity':{'file_name':f'R-FY2025-{n:02}.xlsx'},'tables':[{'rows':[{'cells':[{'value':'April to March'}]}]}]}, {'sheet':''}, ['Apr'])),settings=s)
out=dict(normalization=summary,cases=rows,reference_sensitivity=unknown,pint=quantity,minimized_counterexamples=[dict(kind='duplicate period members not detected by set completeness helper',input=dup),dict(kind='fiscal end year not validated',input=f'FY2025-{invalid:02}')],maxrss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
(R/'results/normalization.json').write_text(json.dumps(out,indent=2));print(json.dumps({k:v for k,v in out.items() if k not in ['cases','reference_sensitivity']},indent=2))
