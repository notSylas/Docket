from api import *
import sys,time
q=sys.argv[1]; g0=gens(); t0=time.time()
c=C(300); c.request('POST','/v1/ask',json.dumps({'question':q,'stream':True}),{'Content-Type':'application/json','Accept':'text/event-stream'})
r=c.getresponse(); print('HTTP',r.status,r.getheader('content-type'),'task',r.getheader('x-docket-task'))
buf=b'';ev=None;events=[]
while True:
    line=r.readline()
    if not line: break
    line=line.decode().rstrip('\n')
    if line.startswith('event:'): ev=line[6:].strip()
    elif line.startswith('data:'): events.append((round(time.time()-t0,2),ev,line[5:].strip()))
for t,e,d in events:
    print(f"{t:6.2f}s {e:8s} {d[:260]}")
print('generations used:',gens()-g0,'total',gens(),'| deltas',sum(1 for _,e,_ in events if e=='delta'))
