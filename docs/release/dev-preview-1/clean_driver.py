# Test harness (not part of the product): drives the PACKAGED docketd over its Unix socket.
import http.client, json, os, socket, subprocess, sys, time, shutil
P = os.environ["PREFIX"]; FILES = "/files"; SOCK = "/tmp/docket-clean.sock"
env = dict(os.environ, DOCKET_SOCKET=SOCK, DOCKET_WORKER_CMD=f"{P}/venv/bin/docket worker", HF_HOME=f"{P}/models/hf", HF_HUB_OFFLINE="1")
d = subprocess.Popen([f"{P}/bin/docketd"], env=env, stdout=subprocess.DEVNULL, stderr=open("/tmp/docketd.log", "w"))
def req(method, path, body=None, stream=False, timeout=600):
    c = http.client.HTTPConnection("localhost", timeout=timeout); c.sock = socket.socket(socket.AF_UNIX); c.sock.settimeout(timeout); c.sock.connect(SOCK)
    c.request(method, path, body=json.dumps(body) if body is not None else None, headers={"Content-Type": "application/json"})
    r = c.getresponse(); return (r.status, r if stream else r.read().decode())
t0 = time.time()
while time.time() - t0 < 120:
    try:
        st = json.loads(req("GET", "/v1/status")[1])
        if st["worker"]["state"] == "up": break
    except Exception: pass
    time.sleep(0.5)
print("startup to worker-up s", round(time.time() - t0, 1), "caps", st["capabilities"])
names = ["notes.txt","handbook.md","sales.csv","contract.docx","budget.xlsx","deck.pptx","report.pdf","scan.pdf"]
t0 = time.time()
code, txt = req("POST", "/v1/imports", {"paths": [f"{FILES}/{n}" for n in names]}); iid = json.loads(txt)["import_id"]
last = None
def hwm(match):
    best = 0
    for pid in os.listdir("/proc"):
        if not pid.isdigit(): continue
        try:
            cmd = open(f"/proc/{pid}/cmdline").read()
            if match in cmd:
                for line in open(f"/proc/{pid}/status"):
                    if line.startswith("VmHWM"): best = max(best, int(line.split()[1]) // 1024)
        except Exception: pass
    return best
peak_import = 0
while True:
    peak_import = max(peak_import, hwm("import-run"))
    s = json.loads(req("GET", f"/v1/imports/{iid}")[1])
    if s["state"] in ("succeeded", "partial", "failed", "cancelled"): break
    time.sleep(0.5)
print("peak RSS of import process (MB, sampled)", peak_import)
print("import", s["state"], "wall s", round(time.time() - t0, 1), [(f["name"], f["state"]) for f in s["files"]])
docs = json.loads(req("GET", "/v1/documents?limit=50")[1])["documents"]
print("documents", [(x["name"], x["file_type"], x["status"], x["chunks"]) for x in docs])
QA = {"notes.txt": ("When does the loading dock open?", "06:30"), "handbook.md": ("What is the daily travel allowance for overnight trips?", "85"),
 "sales.csv": ("How many units were sold in the North region in Q1?", "410"), "contract.docx": ("What is the monthly service fee and the termination notice period?", "8,450"),
 "budget.xlsx": ("How many FTE does the Finance department have?", "11"), "deck.pptx": ("What is the Atlas launch date?", "14 March 2027"),
 "report.pdf": ("What is the warranty period for the pump assembly?", "36"), "scan.pdf": ("What is the scanned invoice total?", "12,980")}
def find_result(o):
    if isinstance(o, dict):
        if "answer" in o and "citations" in o: return o
        for v in o.values():
            r = find_result(v)
            if r: return r
    if isinstance(o, list):
        for v in o:
            r = find_result(v)
            if r: return r
fails = 0
for n in names:
    did = [x["document_id"] for x in docs if x["name"] == n][0]
    q, exp = QA[n]; t0 = time.time()
    code, txt = req("POST", "/v1/tasks", {"kind": "ask", "question": q, "scope": {"documents": [did]}}); tid = json.loads(txt)["task_id"]
    code, r = req("GET", f"/v1/tasks/{tid}/events", stream=True)
    res = None; event = None
    for raw in r:
        line = raw.decode().rstrip("\n")
        if line.startswith("event:"): event = line[6:].strip()
        elif line.startswith("data:"):
            try: res = find_result(json.loads(line[5:])) or res
            except Exception: pass
            if event in ("result", "done", "succeeded") and res: break
    dt = round(time.time() - t0, 1)
    cit = res["citations"] if res else []
    ev = None; ev_text = ""; outcomes = []
    for c in cit:
        code, body = req("POST", "/v1/evidence/get", {"task_id": tid, "chunk_id": c["chunk_id"]})
        e = json.loads(body); outcomes.append(e.get("outcome"))
        if e.get("outcome") == "ok":
            ev = ev or e; ev_text += " " + (e.get("passage") or {}).get("text", "")
    ok = bool(res) and exp in res["answer"] and any(c["source_display_name"] == n for c in cit) and bool(cit) and all(o == "ok" for o in outcomes) and exp.split()[0].strip(",") in ev_text
    fails += 0 if ok else 1
    print(n, "OK" if ok else "FAIL", dt, "s |", (res or {}).get("answer", "")[:90].replace("\n", " "), "| evidence", ev and ev.get("outcome"), "| loc", ev and (ev.get("passage") or {}).get("location"))
print("FORMAT FAILURES", fails)
print("worker peak RSS MB", hwm("docket worker"), "| docketd", hwm("bin/docketd"))
print("network/download mentions in logs:", subprocess.run("grep -ciE 'initiating download|huggingface.co|modelscope' /tmp/docketd.log", shell=True, capture_output=True, text=True).stdout.strip())
d.terminate(); d.wait(); time.sleep(1)
# --- restart persistence
d = subprocess.Popen([f"{P}/bin/docketd"], env=env, stdout=subprocess.DEVNULL, stderr=open("/tmp/docketd2.log", "w"))
t0 = time.time()
while time.time() - t0 < 60:
    try:
        if json.loads(req("GET", "/v1/status")[1])["worker"]["state"] == "up": break
    except Exception: pass
    time.sleep(0.5)
docs2 = json.loads(req("GET", "/v1/documents?limit=50")[1])["documents"]
print("after restart documents", len(docs2), sorted({x["status"] for x in docs2}))
did = [x["document_id"] for x in docs2 if x["name"] == "contract.docx"][0]
code, txt = req("POST", "/v1/tasks", {"kind": "ask", "question": "What is the termination notice period?", "scope": {"documents": [did]}}); tid = json.loads(txt)["task_id"]
code, r = req("GET", f"/v1/tasks/{tid}/events", stream=True); res = None; event = None
for raw in r:
    line = raw.decode().rstrip("\n")
    if line.startswith("event:"): event = line[6:].strip()
    elif line.startswith("data:"):
        try: res = find_result(json.loads(line[5:])) or res
        except Exception: pass
        if event in ("result", "done", "succeeded") and res: break
print("after restart answer:", (res or {}).get("answer", "")[:100].replace("\n", " "))
# --- crash during a larger import, then recovery on restart
big = [f"/big/report-{i:02d}.md" for i in range(6)]
code, txt = req("POST", "/v1/imports", {"paths": big}); iid = json.loads(txt)["import_id"]
t0 = time.time()
while time.time() - t0 < 120:
    s2 = json.loads(req("GET", f"/v1/imports/{iid}")[1])
    if sum(f["state"] == "ingested" for f in s2["files"]) >= 1: break
    time.sleep(0.3)
def kill_all(*needles):
    me = os.getpid()
    for pid in os.listdir("/proc"):
        if pid.isdigit() and int(pid) != me:
            try:
                cmd = open(f"/proc/{pid}/cmdline").read().replace("\0", " ")
                if any(n in cmd for n in needles) and "kill_all" not in cmd and "bash -c" not in cmd: os.kill(int(pid), 9)
            except Exception: pass
kill_all("import-run", "bin/docketd", "docket worker", "multiprocessing"); time.sleep(2)
d = subprocess.Popen([f"{P}/bin/docketd"], env=env, stdout=subprocess.DEVNULL, stderr=open("/tmp/docketd3.log", "w"))
t0 = time.time()
while time.time() - t0 < 60:
    try:
        if json.loads(req("GET", "/v1/status")[1])["worker"]["state"] == "up": break
    except Exception: pass
    time.sleep(0.5)
for waited in (6, 20, 40):
    time.sleep(waited if waited == 6 else (waited - (6 if waited == 20 else 20)))
    docs3 = json.loads(req("GET", "/v1/documents?limit=50&query=report-")[1])["documents"]
    print(f"after crash+restart (+{waited}s)", [(x["name"], x["status"], x.get("error")) for x in docs3])
    if any(x["status"] == "failed" for x in docs3): break
code, txt = req("POST", "/v1/imports", {"paths": big}); iid = json.loads(txt)["import_id"]
while True:
    s2 = json.loads(req("GET", f"/v1/imports/{iid}")[1])
    if s2["state"] in ("succeeded", "partial", "failed", "cancelled"): break
    time.sleep(0.5)
docs4 = json.loads(req("GET", "/v1/documents?limit=50&query=report-")[1])["documents"]
print("after re-import", s2["state"], [(x["name"], x["status"]) for x in docs4])
d.terminate(); time.sleep(1)
