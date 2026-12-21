"""Scratch-only evaluator tooling; real daemon, real worker; no bundled questions."""
import argparse, hashlib, http.client, json, os, shutil, socket, subprocess, time
from pathlib import Path
HERE = Path(__file__).resolve().parent
REPO = HERE.parents[3]
DOCKET = REPO / 'backend/.venv/bin/docket'
DAEMON = REPO / 'voice-rd/build/docketd-target/release/docketd'

class UnixHTTP(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__('localhost', timeout=300)
        self.path = str(path)
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)

def main():
    p = argparse.ArgumentParser()
    p.add_argument('action', choices=['prepare','launch','evaluate','verify'])
    p.add_argument('--arm', choices=['baseline','candidate'], default='candidate')
    for key in ['work','docs','cases','out']:
        p.add_argument('--'+key, type=Path)
    a = p.parse_args()
    if a.action == 'verify':
        m = json.loads((HERE/'manifest.json').read_text())
        bad = [n for n,h in m['sha256'].items() if not (REPO/n).is_file() or hashlib.sha256((REPO/n).read_bytes()).hexdigest()!=h]
        if bad: raise SystemExit('Hash mismatch: '+', '.join(bad))
        print('Frozen hashes match.'); return
    if not a.work: p.error('--work is required')
    work = a.work.expanduser().resolve()
    if not str(work).startswith('/tmp/docket-independent-'):
        p.error('--work must be a dedicated /tmp/docket-independent-* directory')
    env = {k:v for k,v in os.environ.items() if not k.startswith('DOCKET_')}
    settings = json.loads((HERE/f'{a.arm}-settings.json').read_text())
    settings['data_dir'] = str(work/'library')
    for k,v in settings.items():
        if v is not None: env['DOCKET_'+k.upper()] = v if isinstance(v,str) else json.dumps(v)
    env.update(DOCKET_SOCKET=str(work/'docketd.sock'), DOCKET_NO_HISTORY='1',
        DOCKET_WORKER_CMD=f'{DOCKET} worker', PYTHONPATH=str(REPO/'backend/src'),
        OLLAMA_HOST='http://127.0.0.1:11434', HF_HUB_OFFLINE='1', TRANSFORMERS_OFFLINE='1')
    if a.action == 'prepare':
        if not a.docs or not a.docs.is_dir(): p.error('--docs must name evaluator-owned documents')
        work.mkdir(exist_ok=False)
        shutil.copytree(a.docs,work/'docs')
        (work/'library').mkdir()
        (work/'effective-env.json').write_text(json.dumps({k:v for k,v in env.items() if k.startswith('DOCKET_')},indent=2))
        for cmd in [['sources','add',str(work/'docs')],['ingest','--all'],['status']]:
            subprocess.run([str(DOCKET),*cmd],env=env,check=True)
    elif a.action == 'launch':
        if not (work/'library/docket.sqlite3').is_file(): p.error('prepare scratch first')
        if (work/'docketd.sock').exists(): p.error('socket exists; choose a fresh scratch area')
        os.execve(DAEMON,[str(DAEMON)],env)
    else:
        if not a.cases or not a.out: p.error('--cases and --out are required')
        with a.out.open('x') as output:
            for line in a.cases.read_text().splitlines():
                if not line.strip(): continue
                c=json.loads(line); body={'question':c['question']}
                if c.get('history'): body['history']=c['history']
                conn=UnixHTTP(work/'docketd.sock'); start=time.monotonic()
                row={'id':c['id'],'arm':a.arm,'request':body}
                try:
                    conn.request('POST','/v1/ask',body=json.dumps(body),headers={'Content-Type':'application/json'})
                    res=conn.getresponse(); row.update(status=res.status,response=json.loads(res.read()))
                except Exception as exc: row['error']=repr(exc)
                finally: conn.close()
                row['seconds']=time.monotonic()-start
                output.write(json.dumps(row)+'\n'); output.flush()
if __name__=='__main__': main()
