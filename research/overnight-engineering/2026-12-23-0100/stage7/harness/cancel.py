"""Start a turn, cancel it mid-flight via /v1/kernel/cancel, record outcome, tasks and processes."""
import sys, json, time, uuid, http.client, socket, threading, subprocess
sock, ledger, out, delay, q = sys.argv[1], sys.argv[2], sys.argv[3], float(sys.argv[4]), sys.argv[5]
class C(http.client.HTTPConnection):
    def __init__(s): super().__init__("docket", timeout=600)
    def connect(s): s.sock = socket.socket(socket.AF_UNIX); s.sock.settimeout(600); s.sock.connect(sock)
def call(m, u, b=None):
    c = C(); c.request(m, u, json.dumps(b) if b is not None else None, {"Content-Type": "application/json"} if b is not None else {})
    r = c.getresponse(); return r.status, json.loads(r.read() or b"null")
def ps(): return subprocess.run("pgrep -af 'docketd|alpha/worker.py|import-run|kernel_worker'", shell=True, capture_output=True, text=True).stdout
n0 = len([l for l in open(ledger) if l.strip()])
procs_before = ps(); tasks_before = call("GET", "/v1/tasks")[1]
rid = uuid.uuid4().hex; res = {}
def run():
    t = time.time(); res["status"], res["reply"] = call("POST", "/v1/kernel/turns", {"utterance": q, "conversation_id": uuid.uuid4().hex, "request_id": rid}); res["wall_s"] = round(time.time() - t, 2)
th = threading.Thread(target=run); t0 = time.time(); th.start(); time.sleep(delay)
cs = call("POST", "/v1/kernel/cancel", {"scope": "task", "request_id": rid}); t_cancel = round(time.time() - t0, 2)
th.join(120)
time.sleep(1.5)
n1 = len([l for l in open(ledger) if l.strip()])
rec = {"question": q, "request_id": rid, "cancel_after_s": t_cancel, "cancel_response": cs, "turn_http": res.get("status"), "turn_wall_s": res.get("wall_s"), "reply": res.get("reply"),
       "ledger_before": n0, "ledger_after": n1, "generations": n1 - n0, "tasks_before": tasks_before, "tasks_after": call("GET", "/v1/tasks")[1], "procs_before": procs_before, "procs_after": ps()}
json.dump(rec, open(out, "w"), indent=1, ensure_ascii=False)
t = (res.get("reply") or {}).get("turn", {})
print(json.dumps({"cancel_resp": cs, "status": t.get("status"), "answer": t.get("answer"), "turn_wall": res.get("wall_s"), "gens": n1 - n0, "ledger": f"{n0+1}-{n1}"}, indent=1))
print("procs same:", procs_before == rec["procs_after"])
