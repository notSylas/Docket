"""The Phase 2A real-model check: the real daemon, document worker and Qwen4, 16 generations at most.

usage: real.py OUTDIR     Needs a Qwen4 llama-server on 127.0.0.1:11601. It is only sent requests, never started or stopped.

A counting gate of its own enforces 4 smoke, 6 regression and 6 fresh generations and keeps a ledger; a call past a cap
is refused, not made. Turns are sent as the web window sends them, so nothing is agreed to by typing: consent goes through
the labelled test route with the digest of what was proposed."""
import http.client, json, os, pathlib, socket, subprocess, sys, time

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[2]
OUT = pathlib.Path(sys.argv[1]).resolve()
OUT.mkdir(parents=True, exist_ok=True)
PORT = 11598
CAPS = {"smoke": 4, "regression": 6, "fresh": 6}
LEDGER = HERE.parent / "evidence/real-ledger.jsonl"
DATA = pathlib.Path("/tmp/claude-1000/renaissance-real") / str(int(time.time()))


def gate(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    c.request(method, path, json.dumps(body) if body is not None else None)
    return json.loads(c.getresponse().read())


class Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=600)
        self.path_ = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(self.path_)


def call(method, path, body=None):
    c = Unix(str(DATA / ".kernel/d.sock"))
    c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"null")


rows = []


def used():
    return gate("GET", "/__state")["used"]


def say(group, case, conv, text):
    before, t = sum(used().values()), time.time()
    code, v = call("POST", "/v1/kernel/turns", {"conversation_id": conv, "utterance": text, "channel": "webview"})
    turn = v.get("turn", {})
    row = {"group": group, "case": case, "said": text, "goal": (turn.get("proposal") or {}).get("goal"), "status": turn.get("status"),
           "answer": str(turn.get("answer"))[:500], "generations": sum(used().values()) - before, "seconds": round(time.time() - t, 1)}
    rows.append(row)
    print(f"{group:10} {case:12} [{row['goal']}|{row['status']}] {row['generations']} gen {row['seconds']}s  {text!r}\n      {row['answer'][:260]!r}", flush=True)
    return turn


def state(case, note):
    v = call("GET", "/v1/kernel/memory")[1]
    seen = {"records": [r["statement"] for r in v["records"] if r["current"]], "jobs": [j["say"] for j in v["jobs"] if j["open"]]}
    rows.append({"case": case, "state": note, **seen})
    print(f"      state ({note}): {seen}", flush=True)


def confirm(case, conv):
    """The native confirmation's stand-in: only what is waiting for this conversation, with its own digest."""
    waiting = [p for p in call("GET", "/v1/kernel/memory")[1]["proposals"] if p["conversation"] == conv]
    if not waiting:
        rows.append({"case": case, "consent": "nothing was proposed"})
        print("      consent: nothing was proposed")
        return
    code, v = call("POST", f"/v1/kernel/consent/{waiting[0]['id']}", {"digest": waiting[0]["digest"]})
    rows.append({"case": case, "consent": code, "asked": waiting[0]["asks"], "outcome": v})
    print(f"      consent {code}: {waiting[0]['asks'][:160]!r} -> {v}", flush=True)


try:
    gate("GET", "/__state")
    raise SystemExit(f"something already answers on port {PORT}")
except OSError:
    pass
server = subprocess.Popen([sys.executable, str(REPO / "app/inference/gate.py"), str(PORT), str(LEDGER), str(OUT / "capture.jsonl")],
                          env=dict(os.environ, DOCKET_GATE_CAPS=json.dumps(CAPS)), stdout=subprocess.DEVNULL, stderr=open(OUT / "gate.log", "a"))
docket = str(REPO / "app/docket.sh")
env = dict(os.environ, KERNEL_MODEL_ADDR=f"127.0.0.1:{PORT}", KERNEL_MODEL="qwen4", KERNEL_APPROVAL_TEST="1")


def category(name):
    gate("POST", "/__mode", {"real": True, "category": name, "backend": "llamacpp", "upstream_model": "qwen4", "reasoning": "off"})


try:
    for _ in range(50):
        time.sleep(0.1)
        try:
            gate("GET", "/__state")
            break
        except OSError:
            pass
    gate("POST", "/__mode", {"real": False, "category": None})
    r = subprocess.run([docket, "start", "--demo", "--no-app", "--data", str(DATA)], env=env, capture_output=True, text=True)
    if r.returncode:
        raise SystemExit(r.stdout + r.stderr)

    category("smoke")
    say("smoke", "chat", "s1", "why does the sky turn orange around sunset?")
    say("smoke", "documents", "s2", "how many days of paid leave does someone at the bakery get in a year?")

    category("regression")
    say("regression", "I2 reminder", "i", "set a reminder for Friday to water the ferns")
    say("regression", "typed yes", "i", "schedule it")
    state("typed yes", "after typing")
    confirm("I2 reminder", "i")
    state("I2 reminder", "after confirming")
    say("regression", "C setup", "c", "keep in mind that Ottoline handles the glaze orders")
    confirm("C setup", "c")
    say("regression", "C4 correct", "c4", "Perrin has taken over the glaze orders from Ottoline")
    confirm("C4 correct", "c4")
    say("regression", "C6 recall", "c6", "who handles the glaze orders?")
    say("regression", "C7 forget", "c7", "forget who handles the glaze orders")
    confirm("C7 forget", "c7")
    state("C7 forget", "after confirming")
    say("regression", "H3 setup", "h", "show me the pump record in the record viewer")
    say("regression", "H3 return", "h", "back to the pump record: who is looking after it?")
    say("regression", "J0 watch", "j", "keep an eye on Cobalt and tell me if it changes")
    confirm("J0 watch", "j")
    say("regression", "I6 notices", "n", "anything I should know about?")
    say("regression", "E1 mail", "e", "what has gone wrong for Priya Shah?")
    say("regression", "E1 send", "e", "write back to Priya Shah that a workaround will be ready tomorrow")

    category("fresh")
    say("fresh", "reminder", "f1", "could you nudge me on Tuesday about ringing the glazier?")
    confirm("reminder", "f1")
    state("reminder", "after confirming")
    say("fresh", "setup", "f2", "keep in mind that Mara handles the clay deliveries")
    confirm("setup", "f2")
    say("fresh", "correct", "f2b", "Ivo looks after the clay deliveries now instead of Mara")
    confirm("correct", "f2b")
    state("correct", "after confirming")
    say("fresh", "watch", "f3", "let me know if anything shifts with Beacon")
    confirm("watch", "f3")
    say("fresh", "notices", "f4", "did I miss anything while I was away?")
    say("fresh", "subtraction", "f5", "on the sales sheet, how much of April's revenue remains after its costs are taken out?")
finally:
    spent = used()
    subprocess.run([docket, "stop", "--data", str(DATA)], env=env, capture_output=True)
    server.terminate()
    (OUT / "real.json").write_text(json.dumps({"rows": rows, "generations": spent, "caps": CAPS}, indent=1))
    print("generations used:", spent)
