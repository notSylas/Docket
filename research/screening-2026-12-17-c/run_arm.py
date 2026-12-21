"""One screening arm through the real Rust daemon + Python worker. Usage: run_arm.py A|C [--dry-lifecycle]
A = production-default baseline (research/external-tech-eval/results/baseline-runtime.json); C = candidate (experimental-settings.json).
Never resets a ledger. Every generation is recorded before dispatch by budget.py (hard caps)."""
import os,sys,json,time,subprocess,signal,socket,http.client,shutil,hashlib,tempfile,urllib.request
from pathlib import Path
R=Path(__file__).resolve().parent;repo=R.parents[1];ENV=repo/'research/external-tech-eval/.venv/bin/python'
arm=sys.argv[1];dry='--dry-lifecycle' in sys.argv
assert arm in('A','C')
sys.path.insert(0,str(R))
COMMIT='d030b20c08e24747e84aeaee4c3ff288355fe7a8'
def sh(*a,**k):return subprocess.check_output(a,text=True,**k).strip()
# ---- preflight identity
assert sh('git','rev-parse','HEAD',cwd=repo)==COMMIT,'HEAD is not the frozen candidate'
man=json.loads((repo/'research/candidate-2026-12-17-c/MANIFEST.json').read_text())
bad=[p for p,v in man['source_inventory_sha256'].items() if hashlib.sha256((repo/p).read_bytes()).hexdigest()!=v]
assert not bad,bad
committed_bad=[p for p,v in man['source_inventory_sha256'].items() if hashlib.sha256(subprocess.check_output(['git','show','HEAD:'+p],cwd=repo)).hexdigest()!=v]
assert not committed_bad,committed_bad
DAEMON=Path('/tmp/dk-screening/target/release/docketd')
assert hashlib.sha256(DAEMON.read_bytes()).hexdigest()==man['daemon']['binary']['sha256'],'daemon is not the pinned build'
tags={m['name']:m['digest'] for m in json.load(urllib.request.urlopen('http://127.0.0.1:11434/api/tags'))['models']}
for n,d in man['models']['digests'].items():assert tags.get(n)==d,(n,tags.get(n))
if arm=='A':
    cfg={k[len('DOCKET_'):].lower():v for k,v in json.loads((repo/'research/external-tech-eval/results/baseline-runtime.json').read_text()).items() if k.startswith('DOCKET_') and k not in('DOCKET_DATA_DIR','DOCKET_SOCKET','DOCKET_WORKER_CMD','DOCKET_NO_HISTORY','DOCKET_EMBED_TOKENIZER')}
else:
    cfg={k:v for k,v in json.loads((repo/'research/final-semantic-checkpoint-2026-12-17/experimental-settings.json').read_text()).items() if v is not None and k not in('data_dir','embed_tokenizer')}
work=Path('/tmp/dk-screening')/f'arm-{arm}'
if work.exists() and not dry:raise SystemExit('arm directory exists; refusing to rerun an arm')
if dry and work.exists():shutil.rmtree(work)
(work/'library').mkdir(parents=True);corp=work/'corpus';shutil.copytree('/tmp/dk-screening/corpus',corp)
env={k:v for k,v in os.environ.items() if not k.startswith(('DOCKET_','SCREEN_'))}
for k,v in cfg.items():env['DOCKET_'+k.upper()]=str(v).lower() if isinstance(v,bool) else (json.dumps(v) if isinstance(v,(list,dict)) else str(v))
sock=work/'docket.sock'
env.update(DOCKET_DATA_DIR=str(work/'library'),DOCKET_SOCKET=str(sock),DOCKET_WORKER_CMD=f'{ENV} {R}/worker.py',PYTHONPATH=f'{repo}/backend/src:{R}',
    OLLAMA_HOST='http://127.0.0.1:11434',DOCKET_NO_HISTORY='1',HF_HUB_OFFLINE='1',TRANSFORMERS_OFFLINE='1',DOCKET_EMBED_TOKENIZER='heuristic',SCREEN_ARM=arm,DOCKET_PARSE_WORKERS='1')
(R/f'results/runtime-{arm}.json').write_text(json.dumps({k:v for k,v in env.items() if k.startswith(('DOCKET_','OLLAMA_','SCREEN_'))},indent=1))
cli=str(repo/'backend/.venv/bin/docket')
def docket(*a):
    p=subprocess.run([cli,*a],env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT,text=True)
    with open(R/f'results/cli-{arm}.log','a') as f:f.write('$ docket '+' '.join(a)+'\n'+p.stdout+'\n')
    return p
for d in ('main','review','restricted'):assert docket('sources','add',str(corp/d)).returncode==0
assert docket('ingest','--all').returncode==0
def revoke(name):
    shutil.rmtree(corp/name);r1=docket('ingest','--all');r2=docket('sources','purge','--help') if False else None
    lst=docket('sources','list').stdout
    return r1,lst
if dry:
    print(docket('sources','list').stdout);print(revoke('restricted')[1]);sys.exit()
class Unix(http.client.HTTPConnection):
    def __init__(self,path,t=400):super().__init__('localhost',timeout=t);self.path=path
    def connect(self):
        self.sock=socket.socket(socket.AF_UNIX,socket.SOCK_STREAM);self.sock.settimeout(self.timeout);self.sock.connect(str(self.path))
def call(path,body=None):
    c=Unix(sock);c.request('POST' if body is not None else 'GET',path,body=json.dumps(body) if body is not None else None,headers={'Content-Type':'application/json'})
    r=c.getresponse();s=r.status;b=r.read().decode();c.close();return s,b
# pre-run revocation control (K11): the restricted source's folder is removed and purged before the daemon starts
revoke('restricted')
Q=json.loads((R/'questions.json').read_text())
log=open(R/f'results/daemon-{arm}.log','a')
proc=subprocess.Popen([str(DAEMON)],env=env,stdout=log,stderr=log,start_new_session=True)
import budget
try:
    for _ in range(240):
        if proc.poll() is not None:raise RuntimeError('daemon exited')
        if sock.exists():
            try:
                s,b=call('/v1/status')
                if s==200:break
            except OSError:pass
        time.sleep(.5)
    else:raise RuntimeError('daemon startup timeout')
    (R/f'results/status-{arm}.json').write_text(b)
    srcs={}
    for line in docket('sources','list').stdout.splitlines():
        parts=line.split()
        if len(parts)>=3 and parts[0].isdigit() and parts[-1].startswith('src_'):srcs[parts[1]]=parts[-1]
    (R/f'results/sources-{arm}.json').write_text(json.dumps(srcs,indent=1))
    # model preload (not a generation): load weights once so first-request latency is comparable across arms
    urllib.request.urlopen(urllib.request.Request('http://127.0.0.1:11434/api/generate',data=json.dumps(dict(model='qwen3:14b',keep_alive='30m')).encode())).read()
    hist={};answers={}
    for q in Q['questions']:
        before=budget.used(arm)
        if budget.used(arm)>=budget.ARM_CAP:
            row=dict(id=q['id'],skipped='arm generation cap reached before this question',calls=0)
        else:
            if q.get('revoke_before'):
                revoke(q['revoke_before']);time.sleep(1)
            payload=dict(question=q['question'])
            if q.get('chain') and q.get('turn',1)>1 and not q.get('setup') and q['chain'] not in('K12',):
                payload['history']=hist[q['chain']][-12:]
            if q.get('scope_source'):
                payload['scope']={'source_id':srcs[q['scope_source']]}
            t0=time.perf_counter()
            try:
                s,b=call('/v1/ask',payload);resp=json.loads(b);err=None
            except Exception as e:
                s,resp,err=None,{},repr(e)
            row=dict(id=q['id'],request=payload,response=resp,http=s,error=err,seconds=time.perf_counter()-t0,calls=budget.used(arm)-before)
            if q.get('chain'):hist.setdefault(q['chain'],[]).append(dict(question=q['question'],answer=resp.get('answer','')))
        with open(R/f'results/raw-{arm}.jsonl','a') as f:f.write(json.dumps(row)+'\n')
        print(arm,q['id'],row.get('http'),(row.get('response') or {}).get('abstained'),round(row.get('seconds',0),2),row['calls'],'| used',budget.used(arm),flush=True)
finally:
    os.killpg(proc.pid,signal.SIGTERM)
    try:proc.wait(timeout=15)
    except subprocess.TimeoutExpired:os.killpg(proc.pid,signal.SIGKILL);proc.wait()
