from harness import *
from oracles import ORACLE
out={}
for qid in IDS:
    p=ORACLE.get(qid)
    r=ask(qid, mode="oracle", plan=p)
    out[qid]=r
    print(qid, '|', r.get('table_status'), '|', (r.get('refusal') or {}).get('code'), '|', ((r.get('refusal') or {}).get('message') or '')[:80], '|', r.get('shown') or r.get('value'), '|', r.get('unit'), '| offered', r['offered'][:3], '| gates', r['gates'], r.get('blocked_generation') or r.get('error') or '', r['seconds'])
json.dump(out, open('stage_b.json','w'), indent=1, default=str)
