import http.client, json, socket, sys, os
SOCK=os.path.expanduser('~/docket-verify-2026-12-21/.kernel/d.sock')
class C(http.client.HTTPConnection):
    def __init__(s,t=60): super().__init__('d',timeout=t)
    def connect(s): s.sock=socket.socket(socket.AF_UNIX); s.sock.settimeout(s.timeout); s.sock.connect(SOCK)
def call(m,u,body=None,raw=None,t=60):
    c=C(t)
    try:
        data=raw if raw is not None else (json.dumps(body) if body is not None else None)
        c.request(m,u,data,{'Content-Type':'application/json'} if data is not None else {})
        r=c.getresponse(); b=r.read()
        try: j=json.loads(b)
        except Exception: j=b.decode('utf8','replace')
        return r.status,j
    finally: c.close()
def gens():
    p=os.path.expanduser('~/Desktop/Rajdeep_Dev/Docket/research/ledgers/docket-generations.jsonl')
    return sum(1 for l in open(p) if l.strip()) if os.path.exists(p) else 0
