"""Count every actual ollama.generate invocation, including gateway retries."""
import os,json,time,fcntl
from pathlib import Path
ROOT=Path(__file__).resolve().parent
LEDGER=ROOT/'results/inference.jsonl'
def instrument():
    import ollama
    original=ollama.generate
    def counted(*args,**kw):
        if kw.get('model') not in ('qwen3:14b',):raise RuntimeError('unapproved generation model')
        with open(LEDGER,'a+') as f:
            fcntl.flock(f,fcntl.LOCK_EX);f.seek(0)
            count=sum(json.loads(x).get('event')=='start' for x in f if x.strip())
            if count>=80:raise RuntimeError('80-call budget exhausted')
            rec=dict(event='start',n=count+1,pid=os.getpid(),time=time.time(),arm=os.environ.get('EXTERNAL_ARM'),model=kw.get('model'))
            f.write(json.dumps(rec)+'\n');f.flush();fcntl.flock(f,fcntl.LOCK_UN)
        return original(*args,**kw)
    ollama.generate=counted
