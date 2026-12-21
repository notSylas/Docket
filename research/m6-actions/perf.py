import json,sys,time,socket,http.client,statistics
sock=sys.argv[1]
class C(http.client.HTTPConnection):
    def connect(self): self.sock=socket.socket(socket.AF_UNIX); self.sock.connect(sock)
def http_(m,p,b=None):
    c=C('d',timeout=90); c.request(m,p,json.dumps(b) if b else None,{'content-type':'application/json'}); r=c.getresponse(); return r.status,json.loads(r.read())
def say(t):
    s=time.time(); code,v=http_('POST','/v1/kernel/turns',{'conversation_id':'perf','utterance':t}); return time.time()-s,code,v
for t in ["Open the browser.","Open Project Atlas."]: say(t)
prop,appr,states=[],[],[]
for i in range(8):
    s,code,v=say("Mark it as completed." if i%2==0 else "Put it on hold.")
    _,l=http_('GET','/v1/kernel/actions'); l=l.get('actions',l) if isinstance(l,dict) else l
    w=[a for a in l if a['state']=='awaiting_approval']
    if not w: print('no proposal',code,str(v)[:200]); break
    prop.append(s); t=time.time(); code,r=http_('POST',f"/v1/kernel/actions/{w[0]['id']}/approve",{'digest':w[0]['digest']}); appr.append(time.time()-t); states.append(r.get('state'))
print(json.dumps({'runs':len(appr),'states':states,'propose_s':[round(x,2) for x in prop],'approve_to_verified_s':[round(x,2) for x in appr],'median_propose':round(statistics.median(prop),2),'median_approve':round(statistics.median(appr),2)}))
