"""One kernel turn through the real daemon socket; records answer, timings and ledger delta. Usage: ask.py SOCK LEDGER OUT.json CONV|- 'question'"""
import sys, json, time, uuid, http.client, socket
sock, ledger, out, conv, q = sys.argv[1:6]
class C(http.client.HTTPConnection):
    def __init__(s): super().__init__("docket", timeout=600)
    def connect(s): s.sock = socket.socket(socket.AF_UNIX); s.sock.settimeout(600); s.sock.connect(sock)
def lines():
    return [l for l in open(ledger) if l.strip()]
before = len(lines())
conv = uuid.uuid4().hex if conv == "-" else conv
rid = uuid.uuid4().hex
c = C(); t0 = time.time()
c.request("POST", "/v1/kernel/turns", json.dumps({"utterance": q, "conversation_id": conv, "request_id": rid}), {"Content-Type": "application/json"})
r = c.getresponse(); body = json.loads(r.read() or b"null"); wall = time.time() - t0
after = len(lines())
rec = {"question": q, "conversation_id": conv, "request_id": rid, "http": r.status, "wall_s": round(wall, 2), "ledger_before": before, "ledger_after": after, "generations": after - before, "reply": body}
json.dump(rec, open(out, "w"), indent=1, ensure_ascii=False)
t = (body or {}).get("turn", {})
print(json.dumps({"wall_s": rec["wall_s"], "gens": rec["generations"], "ledger": f"{before+1}-{after}", "status": t.get("status"), "path": t.get("path"), "answer": t.get("answer"), "cites": [c.get("source_display_name") for c in t.get("citations", [])], "keys": list(body.keys()) if isinstance(body, dict) else None}, ensure_ascii=False, indent=1))
