"""Exercise real native session's Unix API; no model substitution."""
import http.client,json,socket,time,sqlite3
from pathlib import Path
root=Path('/tmp/docket-c14-jl59ctxu');sock=next((root/'run').rglob('*.sock'));out={}
def req(method,path,body=None,timeout=180):
 c=http.client.HTTPConnection('localhost',timeout=timeout);c.sock=socket.socket(socket.AF_UNIX);c.sock.settimeout(timeout);c.sock.connect(str(sock));c.request(method,path,body=json.dumps(body) if body is not None else None,headers={'Content-Type':'application/json'});r=c.getresponse();b=r.read();status=r.status;c.close();return status,b

def ask(question,scope=None):
 t=time.monotonic();status,b=req('POST','/v1/tasks',dict(kind='ask',question=question,scope=scope,stream=False,deadline_ms=180000));assert status==202,(status,b)
 task=json.loads(b)['task_id'];status,events=req('GET',f'/v1/tasks/{task}/events')
 parsed=[json.loads(l[6:]) for l in events.decode().splitlines() if l.startswith('data: ')];return {'task':task,'elapsed_seconds':time.monotonic()-t,'events':parsed}

out['two_document']=ask('What is the Acme contract duration in months and the Falcon budget in USD?')
out['invalid_source']=ask('What is the Acme contract duration?',{'source_id':'src_nonexistent_C14'})
status,b=req('POST','/v1/tasks',{'kind':'ask','question':'Explain every document in the library with a detailed comparison.','stream':True,'deadline_ms':180000});task=json.loads(b)['task_id'];time.sleep(.25)
status,b=req('POST',f'/v1/tasks/{task}/cancel',{});cancel=json.loads(b)
status,b=req('GET',f'/v1/tasks/{task}/events');events=[json.loads(l[6:]) for l in b.decode().splitlines() if l.startswith('data: ')]
out['cancellation']={'response':cancel,'events':events,'no_result_after_cancel':not any(e.get('type')=='result' for e in events)}
con=sqlite3.connect(root/'indexed-library-final/docket.sqlite3');chunk=con.execute('select id from chunks limit 1').fetchone()[0];con.close()
status,b=req('POST','/v1/evidence/get',{'task_id':'nonexistent_C14','chunk_id':chunk});out['unauthorized_evidence']={'http_status':status,'response':json.loads(b)}
(root/'live-api-checks.json').write_text(json.dumps(out,indent=2)+'\n');print(json.dumps(out,indent=2))
