import sys; sys.path.insert(0, "/tmp/claude-1000/-home-pc-Desktop-Rajdeep-Dev-Local-Agent/384ddb6d-4e93-4733-80a0-dd395804e09c/scratchpad/ws")
import ws
R = "/tmp/claude-1000/-home-pc-Desktop-Rajdeep-Dev-Local-Agent/384ddb6d-4e93-4733-80a0-dd395804e09c/scratchpad/rc"
ws.S = R; ws.BIN = "/home/pc/Desktop/Rajdeep_Dev/Local_Agent-rust/app/target/release"
from ws import *
def rss(match):
    tot = 0
    for pid in os.listdir("/proc"):
        if pid.isdigit():
            try:
                cmd = open(f"/proc/{pid}/cmdline").read().replace("\0", " ")
                if match in cmd and "pgrep" not in cmd:
                    for l in open(f"/proc/{pid}/status"):
                        if l.startswith("VmHWM"): tot = max(tot, int(l.split()[1]) // 1024)
            except Exception: pass
    return tot
D = f"{R}/data-rc"
t0 = time.time(); d = Daemon(D); print("release daemon + worker up (warm): %.1f s" % (time.time() - t0))
docs = {x["name"]: x["document_id"] for x in d.docs()}
lat = []
for n, q in [("contract.docx", "What is the monthly service fee?"), ("report.pdf", "What is the warranty period?"), ("deck.pptx", "What is the Atlas launch date?")]:
    t0 = time.time(); st, r = d.ask(q, [docs[n]]); lat.append(round(time.time() - t0, 1))
print("answer latency s (single doc, warm)", lat)
a, b = docs["notes.txt"], docs["handbook.md"]
t0 = time.time(); st, r = d.ask("What does each document say about times or allowances?", [a, b]); print("two-doc question s", round(time.time() - t0, 1), r.get("completeness"))
print("worker peak RSS MB", rss("docket worker"), "| docketd MB", rss("release/docketd"))
d.stop()
# large library listing through the release daemon
import subprocess
for n in (5000, 20000):
    B = f"{R}/data-big{n}/store"; shutil.rmtree(f"{R}/data-big{n}", ignore_errors=True); os.makedirs(f"{R}/data-big{n}")
    subprocess.run(["/home/pc/Desktop/Rajdeep_Dev/Local_Agent/backend/.venv/bin/python", f"{R}/../ws/biglib.py", B, str(n)], capture_output=True)
    d = Daemon(B)
    def t(path):
        t0 = time.time(); st, body = d.req("GET", path); return round((time.time() - t0) * 1000), json.loads(body)
    r = {"first page": t("/v1/documents?limit=50&offset=0")[0], "last page": t(f"/v1/documents?limit=50&offset={n-50}")[0],
         "search needle": t("/v1/documents?query=needle")[0], "search dept7": t("/v1/documents?query=dept7&limit=50")[0], "ids(4)": t("/v1/documents?ids=doc_x,doc_y")[0]}
    print(n, "documents (ms, release daemon):", r)
    d.stop()
