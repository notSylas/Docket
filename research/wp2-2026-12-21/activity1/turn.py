from api import *
import sys,time,uuid
L=os.path.expanduser('~/Desktop/Rajdeep_Dev/Docket/research/ledgers/docket-generations.jsonl')
def lines(): return [json.loads(l) for l in open(L)] if os.path.exists(L) else []
conv=sys.argv[1] if sys.argv[1]!='new' else 'conv-'+uuid.uuid4().hex[:8]
q=sys.argv[2]; before=lines(); t=time.time()
s,r=call('POST','/v1/kernel/turns',{'utterance':q,'conversation_id':conv,'request_id':uuid.uuid4().hex},t=300)
dt=time.time()-t; after=lines()
print('conversation',conv,'| HTTP',s,'| wall %.1fs'%dt,'| new generations',len(after)-len(before),[(x.get('by'),x.get('model')) for x in after[len(before):]],'| total',len(after))
if s==200:
    tn=r['turn']; print(json.dumps({k:tn.get(k) for k in ('status','path','grounding','relation','answer','citations','notes')},indent=1)[:1800])
    print('model_calls',r.get('model_calls'),'events',r.get('events'))
    a=tn.get('action') or {}; print('action values',a.get('values'),'evidence',[(e.get('name')) for e in a.get('evidence',[])][:4])
else: print(json.dumps(r)[:600])
open(f'turn-{len(after)}.json','w').write(json.dumps(r,indent=1)) if s==200 else None
