"""Assignment-local ledger, preserving the historical 73-call ledgers unchanged."""
import os,json,time,fcntl
from pathlib import Path
R=Path(__file__).resolve().parent
PRIOR=73
LEDGER=R/'results/inference.jsonl'
def used():
    return sum(1 for line in LEDGER.read_text().splitlines() if line.strip()) if LEDGER.exists() else 0
def instrument():
    import ollama
    original=ollama.generate
    def counted(*args,**kw):
        if kw.get('model')!='qwen3:14b':raise RuntimeError('only Qwen3:14b generation authorized')
        with open(LEDGER,'a+') as f:
            fcntl.flock(f,fcntl.LOCK_EX);f.seek(0)
            n=sum(1 for line in f if line.strip())
            if PRIOR+n>=80:raise RuntimeError('cumulative 80-call budget exhausted')
            f.write(json.dumps(dict(number=PRIOR+n+1,arm=os.environ.get('INTEGRATION_ARM'),stage=os.environ.get('INTEGRATION_STAGE'),time=time.time(),pid=os.getpid(),model=kw['model']))+'\n');f.flush();fcntl.flock(f,fcntl.LOCK_UN)
        t=time.perf_counter()
        response=original(*args,**kw)
        if not kw.get('stream'):
            with open(R/'results/inference-completions.jsonl','a') as f:
                f.write(json.dumps(dict(number=PRIOR+n+1,seconds=time.perf_counter()-t,prompt_tokens=getattr(response,'prompt_eval_count',None),output_tokens=getattr(response,'eval_count',None)))+'\n')
        return response
    ollama.generate=counted
