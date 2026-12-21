"""Screening ledger: every ollama.generate dispatch is recorded BEFORE it is made. Hard caps: per arm and total."""
import os,json,time,fcntl
from pathlib import Path
R=Path(__file__).resolve().parent
LEDGER=R/'results/ledger.jsonl'
TOTAL=150
ARM_CAP=75
def rows():
    return [json.loads(l) for l in LEDGER.read_text().splitlines() if l.strip()] if LEDGER.exists() else []
def used(arm=None):
    return sum(1 for r in rows() if arm is None or r['arm']==arm)
def instrument():
    import ollama
    original=ollama.generate
    arm=os.environ['SCREEN_ARM']
    def counted(*args,**kw):
        if kw.get('model')!='qwen3:14b':raise RuntimeError('only qwen3:14b generation authorized')
        with open(LEDGER,'a+') as f:
            fcntl.flock(f,fcntl.LOCK_EX);f.seek(0)
            rs=[json.loads(l) for l in f if l.strip()]
            if len(rs)>=TOTAL or sum(1 for r in rs if r['arm']==arm)>=ARM_CAP:
                fcntl.flock(f,fcntl.LOCK_UN);raise RuntimeError('screening generation budget exhausted')
            n=len(rs)+1
            f.write(json.dumps(dict(number=n,arm=arm,question=os.environ.get('SCREEN_Q',''),time=time.time(),pid=os.getpid(),model=kw['model'],stream=bool(kw.get('stream'))))+'\n');f.flush();fcntl.flock(f,fcntl.LOCK_UN)
        t=time.perf_counter();response=original(*args,**kw)
        if not kw.get('stream'):
            with open(R/'results/completions.jsonl','a') as f:
                f.write(json.dumps(dict(number=n,seconds=time.perf_counter()-t,prompt_tokens=getattr(response,'prompt_eval_count',None),output_tokens=getattr(response,'eval_count',None)))+'\n')
        return response
    ollama.generate=counted
