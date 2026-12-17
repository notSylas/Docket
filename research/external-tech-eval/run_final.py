"""Real daemon + instrumented real worker; new synthetic development cases only."""
import os,json,time,subprocess,signal,socket,http.client,hashlib,urllib.request
from pathlib import Path
R=Path(__file__).resolve().parent;repo=R.parents[1]
class Unix(http.client.HTTPConnection):
    def __init__(self,path,timeout=150):super().__init__('localhost',timeout=timeout);self.path=path
    def connect(self):self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.settimeout(self.timeout);self.sock.connect(str(self.path))
def call(sock,path,body=None):
    c=Unix(sock);c.request('POST' if body is not None else 'GET',path,body=json.dumps(body) if body is not None else None,headers={'Content-Type':'application/json'});r=c.getresponse();s=r.read().decode();status=r.status;c.close();return status,s
cases=[
 {'id':'lookup','question':'What was the Revenue (USD) for May in Revenue-2025.csv?'},
 {'id':'aggregate','question':'What is the sum of Revenue (USD) for April, May and June in Revenue-2025.csv?'},
 {'id':'difference','question':'What is the difference between Revenue (USD) in June and April in Revenue-2025.csv?'},
 {'id':'ratio','question':'What percentage of June Revenue (USD) was June Cost (USD) in Revenue-2025.csv?'},
 {'id':'completeness','question':'Report June Revenue (USD) from Revenue-2025.csv and June Energy (kWh) from Energy-2025.csv.'},
 {'id':'followup','question':'What is the sum of that and June Revenue (USD) in Revenue-2025.csv?','history':[{'question':'What was May Revenue (USD) in Revenue-2025.csv?','answer':'May Revenue was 200.20 USD.'}]},
 {'id':'missing','question':'What was July Revenue (USD) in Revenue-2025.csv?'},
 {'id':'unit','question':'What is the sum of June Revenue (USD) from Revenue-2025.csv and June Energy (kWh) from Energy-2025.csv?'}]
# Reuse unchanged cases from the initial run.
cases=[c for c in cases if c['id'] in ['lookup','difference','unit']]
work=Path(json.loads((R/'results/live-work.json').read_text())['work'])
tags=json.load(urllib.request.urlopen('http://127.0.0.1:11434/api/tags'))
(R/'results/live-models.json').write_text(json.dumps(tags,indent=2))
assert any(m['name']=='qwen3:14b' for m in tags['models'])
for arm in ['operator_final']:
    cfg=json.loads((repo/f'docs/research/upgrade/candidate-freeze-2026-12-17/candidate-settings.json').read_text())
    env={k:v for k,v in os.environ.items() if not k.startswith('DOCKET_')}
    for k,v in cfg.items():
        if v is not None:env['DOCKET_'+k.upper()]=str(v).lower() if isinstance(v,bool) else (json.dumps(v) if isinstance(v,(list,dict)) else str(v))
    sock=work/f'{arm}.sock'
    env.update(DOCKET_DATA_DIR=str(work/'library'),DOCKET_SOCKET=str(sock),DOCKET_WORKER_CMD=f'{repo}/backend/.venv/bin/python {R}/operator_worker.py',PYTHONPATH=str(repo/'backend/src'),OLLAMA_HOST='http://127.0.0.1:11434',DOCKET_NO_HISTORY='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',EXTERNAL_ARM=arm,DOCKET_EMBED_TOKENIZER='heuristic')
    (R/f'results/{arm}-runtime.json').write_text(json.dumps({k:v for k,v in env.items() if k.startswith('DOCKET_')},indent=2))
    with open(R/f'results/{arm}-daemon.log','w') as log:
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
            else:raise RuntimeError('daemon startup timed out')
            (R/f'results/{arm}-status.json').write_text(body)
            for case in cases:
                ledger=R/'results/inference.jsonl'
                used=len(ledger.read_text().splitlines()) if ledger.exists() else 0
                if used>=60:raise RuntimeError('reserve final 20 calls')
                t=time.perf_counter();status,body=call(sock,'/v1/ask',{k:v for k,v in case.items() if k!='id'})
                result=dict(arm=arm,id=case['id'],question=case['question'],http=status,seconds=time.perf_counter()-t,sse=body)
                with open(R/'results/live-raw.jsonl','a') as f:f.write(json.dumps(result)+'\n')
                print(arm,case['id'],status,round(result['seconds'],3),flush=True)
                import psutil
                processes=[psutil.Process(proc.pid),*psutil.Process(proc.pid).children(recursive=True)]
                result_memory={str(p.pid):p.memory_info().rss for p in processes if p.is_running()}
                (R/f'results/{arm}-memory.json').write_text(json.dumps(dict(rss_bytes=result_memory,note='Post-request sample, not peak; excludes Ollama'),indent=2))
        finally:
            os.killpg(proc.pid,signal.SIGTERM)
            try:proc.wait(timeout=10)
            except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
