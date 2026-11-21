"""Review-only transport checks against C6's private synthetic worker daemon."""
from pathlib import Path
from http.client import HTTPConnection
import socket,json,time
BASE=Path('/tmp/docket-c6-native');OUT=Path(__file__).parent

def http(method,path,body=None):
 c=HTTPConnection('localhost',timeout=8);c.connect=lambda:None
 c.sock=socket.socket(socket.AF_UNIX);c.sock.settimeout(8);c.sock.connect(str(BASE/'s'))
 c.request(method,path,body=None if body is None else json.dumps(body),headers={'Content-Type':'application/json'})
 r=c.getresponse();data=r.read();code=r.status;c.close();return code,json.loads(data)
def ready():
 until=time.monotonic()+12
 while time.monotonic()<until:
  st=http('GET','/v1/status')[1]
  if st['worker']['state']=='up' and not st['busy']:return st
  time.sleep(.2)
 raise AssertionError('Worker did not recover')
def terminal(task):
 until=time.monotonic()+10
 while time.monotonic()<until:
  t=next(t for t in http('GET','/v1/tasks')[1]['tasks'] if t['task_id']==task)
  if t['state'] in ('succeeded','failed','cancelled','timed_out'):return t
  time.sleep(.1)
 raise AssertionError(t)
def read(task,chunk='c1'):
 return http('POST','/v1/evidence/get',{'task_id':task,'chunk_id':chunk,'before':1,'after':1})[1]
if __name__=='__main__':
 ready();checks={}
 task=http('POST','/v1/tasks',{'kind':'ask','question':'cite c1 c2','stream':True})[1]['task_id']
 checks['task']=terminal(task);assert checks['task']['state']=='succeeded'
 checks['authorized']=read(task);assert checks['authorized']['outcome']=='ok'
 assert len(checks['authorized']['context_before'])==len(checks['authorized']['context_after'])==1
 checks['uncited']=read(task,'never-cited');assert checks['uncited']['outcome']=='not_cited'
 new=http('POST','/v1/tasks',{'kind':'ask','question':'hang','stream':True})[1]['task_id'];time.sleep(.2)
 checks['busy']=read(task);assert checks['busy']['outcome']=='busy'
 http('POST',f'/v1/tasks/{new}/cancel');checks['cancelled']=terminal(new);ready()
 checks['after_worker_restart']=read(task);assert checks['after_worker_restart']['outcome']=='ok'
 (OUT/'api-smoke.json').write_text(json.dumps(checks,indent=2));print('PASS authorized, neighbours, uncited rejection, busy, cancellation, grant after worker recovery')
