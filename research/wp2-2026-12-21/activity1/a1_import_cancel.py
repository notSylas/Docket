from api import *
import glob,time
paths=sorted(glob.glob(os.path.expanduser('~/docket-verify-2026-12-21-extra/*.md')))
before=call('GET','/v1/documents')[1].get('total')
print('docs before',before)
s,r=call('POST','/v1/imports',{'paths':paths}); print('start',s,r); iid=r['import_id']
time.sleep(0.4)
s2,r2=call('POST',f'/v1/imports/{iid}/cancel',{}); print('cancel',s2,json.dumps(r2)[:200])
for _ in range(60):
    st=call('GET',f'/v1/imports/{iid}')[1]
    if st.get('state') not in ('running','cancelling','queued'): break
    time.sleep(0.5)
print('final state',json.dumps(st)[:300])
print('docs after',call('GET','/v1/documents')[1].get('total'),'generations',gens())
