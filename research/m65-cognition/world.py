"""One scratch Docket behind the gate, and turns against it. Used by every M6.5 run."""
import http.client, json, os, shutil, socket, subprocess, sys, time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
SCRATCH = os.environ.get("M65_SCRATCH", "/tmp/claude-1000/s/143831081481/scratchpad/m65")
PORT = int(os.environ.get("M65_GATE_PORT", "11599"))


class Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=600)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(self.path)


def gate(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    c.request(method, path, json.dumps(body) if body is not None else None)
    return json.loads(c.getresponse().read())


def start_gate():
    try:
        return gate("GET", "/__state")
    except OSError:
        pass
    os.makedirs(SCRATCH, exist_ok=True)
    subprocess.Popen([sys.executable, f"{HERE}/gate.py", str(PORT), f"{HERE}/ledger.jsonl", f"{SCRATCH}/capture.jsonl"],
                     start_new_session=True, stdout=subprocess.DEVNULL, stderr=open(f"{SCRATCH}/gate.log", "a"))
    for _ in range(50):
        time.sleep(0.1)
        try:
            return gate("GET", "/__state")
        except OSError:
            continue
    raise SystemExit("the gate did not start")


class World:
    """A fresh scratch library, mailbox, portal state and daemon."""

    def __init__(self, name, site="studio", model="qwen3:14b", env=None, mail=True, web=True, cognition=False):
        start_gate()
        self.data = f"{SCRATCH}/{name}"
        self.env = dict(os.environ, KERNEL_MODEL_ADDR=f"127.0.0.1:{PORT}", KERNEL_MODEL=model, KERNEL_APPROVAL_TEST="1", **(env or {}))
        self.args = ["--data", self.data]
        if os.path.exists(self.data):
            subprocess.run([f"{REPO}/app/kernel.sh", "stop", *self.args], env=self.env, capture_output=True)
            if not os.path.exists(f"{self.data}/.docket-kernel-scratch"):
                raise SystemExit(f"refusing to clear {self.data}: not a scratch directory")
            shutil.rmtree(self.data)
        flags = ["--sample", "--actions"] + (["--mail"] if mail else []) + (["--web", "--site", site] if web else []) + (["--cognition"] if cognition else [])
        r = subprocess.run([f"{REPO}/app/kernel.sh", "start", *self.args, *flags], env=self.env, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(r.stdout + r.stderr)
        self.sock = f"{self.data}/.kernel/d.sock"

    def call(self, method, url, body=None):
        c = Unix(self.sock)
        c.request(method, url, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"null")

    def actions(self):
        return self.call("GET", "/v1/kernel/actions")[1]["actions"]

    def say(self, conv, said):
        start = time.time()
        if said.startswith("!"):
            waiting = [a for a in self.actions() if a["state"] == "awaiting_approval"]
            if not waiting:
                return {"said": said, "result": "nothing waiting"}
            a = waiting[-1]
            code, v = self.call("POST", f"/v1/kernel/actions/{a['id']}/{said[1:]}", {"digest": a["digest"]} if said == "!approve" else None)
            return {"said": said, "http": code, "state": v.get("state"), "report": v.get("report")}
        before = {a["id"] for a in self.actions()}
        code, v = self.call("POST", "/v1/kernel/turns", {"conversation_id": conv, "utterance": said})
        t = v.get("turn", {})
        now = self.actions()
        return {"said": said, "status": t.get("status"), "path": t.get("path"), "tool": (t.get("action") or {}).get("tool"),
                "proposal": t.get("proposal"), "answer": t.get("answer"), "notes": t.get("notes"), "model_calls": v.get("model_calls"),
                "proposed": [{"tool": a["tool"], "account": a["account"], "target": a["target"], "preview": dict(a["preview"])}
                             for a in now if a["id"] not in before],
                "waiting": [{"tool": a["tool"], "target": a["target"]} for a in now if a["state"] == "awaiting_approval"],
                "wall_ms": round((time.time() - start) * 1000)}

    def stop(self):
        subprocess.run([f"{REPO}/app/kernel.sh", "stop", *self.args], env=self.env, capture_output=True)
