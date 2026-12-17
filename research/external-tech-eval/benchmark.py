import json,time,statistics,resource,importlib.metadata as md
from pathlib import Path
from decimal import Decimal
from relational import Cell,Relational
R=Path(__file__).resolve().parent
cells=[Cell(str(i),'v','A' if i%2 else 'B',i,'revenue',Decimal(i)/100,'USD',(str(i),)) for i in range(10000)]
t=time.perf_counter();db=Relational(cells,{'v'});setup=time.perf_counter()-t
samples={}
for name,fn in [('duckdb',lambda:db.aggregate('revenue')[0]['value']),('decimal',lambda:sum((c.value for c in cells),Decimal(0)))]:
    ts=[]
    for i in range(100):
        t=time.perf_counter();answer=fn();ts.append((time.perf_counter()-t)*1000)
    samples[name]=dict(median_ms=statistics.median(ts),p95_ms=sorted(ts)[94],result=str(answer))
assert samples['duckdb']['result']==samples['decimal']['result'] or Decimal(samples['duckdb']['result'])==Decimal(samples['decimal']['result'])
db.close()
from docket.services.tables.plan import parse_plan
from docket.services.tables.errors import Refusal
unsupported={}
for op in ['group_by','conditional_sum','period_change','join','ratio','multi_stage']:
    try:parse_plan(dict(operation=op,table='T1',column='Revenue'));unsupported[op]='accepted'
    except Refusal:unsupported[op]='refused by existing single-table schema'
out=dict(rows=len(cells),samples=samples,setup_ms=setup*1000,maxrss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss,single_table_schema=unsupported,installed_versions={n:md.version(n) for n in ['hypothesis','pint','duckdb','recognizers-text-date-time','networkx']})
(R/'results/performance.json').write_text(json.dumps(out,indent=2));print(json.dumps(out,indent=2))
