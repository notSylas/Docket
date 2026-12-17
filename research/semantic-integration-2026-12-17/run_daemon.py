"""Integrated candidate only; historical A/B raw results remain immutable.
Same scratch source versions and frozen common settings for matched cases.
"""
import os,json,time,subprocess,signal,socket,http.client,urllib.request,sys
from pathlib import Path
from budget import used
R=Path(__file__).resolve().parent;repo=R.parents[1];old=repo/'research/external-tech-eval'
class Unix(http.client.HTTPConnection):
    def __init__(self,path):super().__init__('localhost',timeout=150);self.path=path
    def connect(self):self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.settimeout(self.timeout);self.sock.connect(str(self.path))
def call(sock,path,body=None):
    c=Unix(sock);c.request('POST' if body is not None else 'GET',path,body=json.dumps(body) if body is not None else None,headers={'Content-Type':'application/json'});r=c.getresponse();status=r.status;body=r.read().decode();c.close();return status,body
work=Path(json.loads((old/'results/live-work.json').read_text())['work'])
if '--adapters' in sys.argv:
    work=Path(json.loads((R/'results/adapter-work.json').read_text())['work'])
assert (work/'library').is_dir()
cfg=json.loads((repo/'docs/research/upgrade/candidate-freeze-2026-12-17/candidate-settings.json').read_text())
assert all(cfg[k] for k in ['table_period_binding','planner_typed_schema','table_combine'])
cfg.update(semantic_recovery_enabled=True,temporal_normalization_enabled=True,physical_units_enabled=True)
env={k:v for k,v in os.environ.items() if not k.startswith('DOCKET_')}
for k,v in cfg.items():
    if v is not None:env['DOCKET_'+k.upper()]=str(v).lower() if isinstance(v,bool) else (json.dumps(v) if isinstance(v,(list,dict)) else str(v))
sock=work/'integrated.sock'
env.update(DOCKET_DATA_DIR=str(work/'library'),DOCKET_SOCKET=str(sock),DOCKET_WORKER_CMD=f'{old}/.venv/bin/python {R}/worker.py',PYTHONPATH=str(repo/'backend/src'),OLLAMA_HOST='http://127.0.0.1:11434',DOCKET_NO_HISTORY='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',DOCKET_EMBED_TOKENIZER='heuristic',INTEGRATION_ARM='integrated',INTEGRATION_STAGE='daemon')
(R/'results/runtime.json').write_text(json.dumps({k:v for k,v in env.items() if k.startswith(('DOCKET_','OLLAMA_'))},indent=2))
tags=json.load(urllib.request.urlopen('http://127.0.0.1:11434/api/tags'))
models={m['name']:m['digest'] for m in tags['models']}
freeze=json.loads((repo/'docs/research/upgrade/candidate-freeze-2026-12-17/models.json').read_text())
assert all(models[n]==d['manifest_sha256'] for n,d in freeze.items())
(R/'results/models.json').write_text(json.dumps({n:models[n] for n in freeze},indent=2))
cases=json.loads((old/'results/live-cases.json').read_text())
if '--post-review' in sys.argv:
    cases=[c for c in cases if c['id'] in ['completeness','unit']]
    env['INTEGRATION_STAGE']='post-review'
    cases += [{'id':'chain-may','question':'What was May Revenue (USD) in Revenue-2025.csv?'},
              {'id':'chain-june','question':'What about June?','chain':'chain-may'},
              {'id':'chain-self-contained-measure','question':'What was June Cost (USD) in Revenue-2025.csv?','chain':'chain-june'}]
else:
    # Real chained conversation: the preceding response comes from this daemon run.
    cases += [{'id':'chain-may','question':'What was May Revenue (USD) in Revenue-2025.csv?'},
              {'id':'chain-june','question':'What about June?','chain':'chain-may'},
              {'id':'chain-self-contained-measure','question':'What was June Cost (USD) in Revenue-2025.csv?','chain':'chain-june'},
              {'id':'wrong-year','question':'What was June 2024 Revenue (USD) in Revenue-2025.csv?'}]
if '--matched-final' in sys.argv:
    env['INTEGRATION_STAGE']='matched-final'
    cases=json.loads((old/'results/live-cases.json').read_text())
if '--adapters' in sys.argv:
    env['INTEGRATION_STAGE']='adapters'
    cases=[{'id':'date-adapter','question':'What Amount (USD) is recorded for June 14, 2025 in Dates.csv?'},
           {'id':'physical-adapter','question':'What is the difference between June Mass in MassA.csv and June Mass in MassB.csv?'}]
if '--final-review' in sys.argv:
    cases=[c for c in cases if c['id'] in ['completeness','unit']]
import hashlib
source_hashes={str(p.relative_to(repo)):hashlib.sha256(p.read_bytes()).hexdigest() for p in (repo/'backend/src/docket').rglob('*.py')}
(R/f'results/source-identity-{env["INTEGRATION_STAGE"]}{"-final" if "--final-review" in sys.argv else ""}.json').write_text(json.dumps(source_hashes,indent=2))
answers={}
with open(R/'results/daemon.log','a') as log:
    proc=subprocess.Popen([str(repo/'voice-rd/build/docketd-target/release/docketd')],env=env,stdout=log,stderr=log,start_new_session=True)
    try:
        for _ in range(120):
            if proc.poll() is not None:raise RuntimeError('daemon exited')
            if sock.exists():
                try:
                    status,body=call(sock,'/v1/status')
                    if status==200:break
                except OSError:pass
            time.sleep(.5)
        else:raise RuntimeError('daemon startup timeout')
        (R/'results/status.json').write_text(body)
        for case in cases:
            if used()>=30 and '--post-review' not in sys.argv:raise RuntimeError('reserve five calls for post-review')
            payload={k:v for k,v in case.items() if k not in ('id','chain')}
            if case.get('chain'):
                prev=answers[case['chain']]
                payload['history']=prev['history']+[{'question':prev['question'],'answer':prev['answer']}]
            before=used();t=time.perf_counter();status,body=call(sock,'/v1/ask',payload)
            response=json.loads(body)
            row=dict(id=case['id'],stage=env['INTEGRATION_STAGE'],request=payload,response=response,http=status,seconds=time.perf_counter()-t,calls=used()-before)
            with open(R/'results/daemon-raw.jsonl','a') as f:f.write(json.dumps(row)+'\n')
            answers[case['id']]=dict(question=case['question'],answer=response.get('answer',''),history=payload.get('history',[]))
            print(case['id'],status,response.get('abstained'),round(row['seconds'],3),row['calls'],flush=True)
    finally:
        os.killpg(proc.pid,signal.SIGTERM)
        try:proc.wait(timeout=10)
        except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
