from harness import *
b=boot(); svc=b['svc']; ctx=b['ctx']
import json
c=json.load(open('/tmp/claude-1000/s/007712336179/scratchpad/wp11/stage_c.json'))
print('a053 contract', json.dumps(c['a053'].get('contract'))[:300])
from docket.services.query.service import stems, TABULAR_SUFFIXES
scope_ids=None
try:
    from docket.services.query.scope import QueryScope
    ids=[v.version_id for v in __import__('docket.services.query.service',fromlist=['x']).load_eligible_versions(ctx.engine)]
except Exception as e: print('ids',e); ids=None
for qid in ('a018','a053'):
    q=QUESTIONS[qid]['question']
    ranked=svc._hybrid(q,None,ids)
    ev=svc._resolver.resolve_many([r.chunk_id for r in ranked])
    print(qid,'top_k',len(ranked))
    w=stems(q); print(' stems',sorted(w))
    for e in ev[:12]:
        ov=len(w & stems(f"{e.source_display_name} {e.text}"))
        print('  ',e.source_display_name, ov, e.text[:90].replace('\n',' '))
print('---- a018 full')
q=QUESTIONS['a018']['question']; ranked=svc._hybrid(q,None,ids); ev=svc._resolver.resolve_many([r.chunk_id for r in ranked])
for e in ev: print(repr(e.text[:230]), len(e.text))
import collections
print('has 2025-06 in top12:', sum('2025-06' in e.text for e in ev))
