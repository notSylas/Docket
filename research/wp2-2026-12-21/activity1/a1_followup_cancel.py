from api import *
import threading,time,uuid
conv=json.load(open('turn-2.json'))['conversation_id']
res={}
def go(name,conv,q,rid):
    t=time.time(); res[name]=(*call('POST','/v1/kernel/turns',{'utterance':q,'conversation_id':conv,'request_id':rid},t=300),time.time()-t)
ra,rb=uuid.uuid4().hex,uuid.uuid4().hex
g0=gens()
ta=threading.Thread(target=go,args=('A',conv,'And April?',ra)); ta.start()
time.sleep(1.0)
tb=threading.Thread(target=go,args=('B','conv-queued','What is the notice period in the supplier agreement?',rb)); tb.start()
time.sleep(0.6)
print('gens while A runs and B waits:',gens()-g0)
t=time.time(); print('cancel B ->',call('POST','/v1/kernel/cancel',{'scope':'task','request_id':rb}),'%.2fs'%(time.time()-t))
tb.join(); ta.join()
for k in 'AB':
    s,r,dt=res[k]; print(k,s,'%.1fs'%dt)
    if s==200: tn=r['turn']; print('  status',tn['status'],'|',(tn.get('answer') or '')[:300].replace('\n',' / '),'| path',tn.get('path'),tn.get('relation'),'| events',r.get('events'),'| calls',r.get('model_calls'))
    else: print('  ',json.dumps(r)[:300])
print('generations used by A+B:',gens()-g0,'total',gens())
json.dump({k:res[k][:2] for k in res},open('followup.json','w'),indent=1)
