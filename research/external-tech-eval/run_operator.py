import os,json,time,resource
from pathlib import Path
from budget import instrument
instrument()
from docket.interfaces.cli.context import AppContext
from docket.infra.inference.gateway import OllamaGateway
from docket.services.tables.engine import TableEngine
from docket.services.tables.query import TableQuery
from operators import OperatorQuery
from sqlalchemy import select
from docket.core.db.models import EvidenceVersion,VersionStatus
R=Path(__file__).resolve().parent
work=Path(json.loads((R/'results/live-work.json').read_text())['work'])
os.environ['DOCKET_DATA_DIR']=str(work/'library')
context=AppContext()
engine=TableEngine(context.session_factory,context.store)
with context.session_factory() as s:
    versions=list(s.scalars(select(EvidenceVersion.id).where(EvidenceVersion.status==VersionStatus.READY)))
records=engine.records(versions)
chunks=[p for r in records.values() for t in r['tables'] for row in t['rows'] for p in row['passages']]
cases=json.loads((R/'results/live-cases.json').read_text())
for arm,cls in [('candidate_mechanism',TableQuery),('operator_mechanism',OperatorQuery)]:
    os.environ['EXTERNAL_ARM']=arm
    svc=cls(engine,OllamaGateway(gen_model='qwen3:14b'),typed_schema=True,combine=True,period_binding=True)
    for c in cases:
        if c.get('history'):continue # direct table service has no conversation input; report untested, not solved
        t=time.perf_counter()
        out=svc.run(c['question'],versions,chunks,named_version_ids=versions)
        row=dict(arm=arm,id=c['id'],seconds=time.perf_counter()-t,status=out.status,answer=out.answer,record=out.record,evidence=[e.chunk_id for e in out.evidence],graph=getattr(svc,'last_graph',None),maxrss_kib=resource.getrusage(resource.RUSAGE_SELF).ru_maxrss)
        with open(R/'results/operator-raw.jsonl','a') as f:f.write(json.dumps(row,default=str)+'\n')
        print(arm,c['id'],out.status,round(row['seconds'],3),flush=True)
