"""The M9.1 harness: one scratch Docket with Qwen4 behind the counting gate, and helpers to talk to it and its tasks.
Start the model first: ../m7-cognition2/llama.sh start 8192 --fit-target 4300.  MODE=scripted runs without any model."""
import http.client, json, os, pathlib, shutil, subprocess, sys, time

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
SCRATCH = pathlib.Path(os.environ.get("M91_SCRATCH", "/tmp/claude-1000/m91-run"))
PORT = 11597
os.environ["M65_SCRATCH"], os.environ["M65_GATE_PORT"] = str(SCRATCH), str(PORT)
sys.path.insert(0, str(REPO / "research/m65-cognition"))
from world import Unix  # noqa: E402


# 60 approved for M9.1, cumulative ceiling 1,327. Scripted runs generate nothing and count nothing.
CAPS = {"fixes": 10, "native": 15, "forms": 15, "frozen": 15, "contingency": 5}


def gate(method, path, body=None):
    c = http.client.HTTPConnection("127.0.0.1", PORT, timeout=30)
    c.request(method, path, json.dumps(body) if body is not None else None)
    return json.loads(c.getresponse().read())


def start_gate():
    try:
        return gate("GET", "/__state")
    except OSError:
        pass
    SCRATCH.mkdir(parents=True, exist_ok=True)
    subprocess.Popen([sys.executable, str(REPO / "app/inference/gate.py"), str(PORT), str(HERE / "ledger.jsonl"), str(SCRATCH / "capture.jsonl")],
                     env=dict(os.environ, DOCKET_GATE_CAPS=json.dumps(CAPS)), start_new_session=True, stdout=subprocess.DEVNULL, stderr=open(SCRATCH / "gate.log", "a"))
    for _ in range(50):
        time.sleep(0.1)
        try:
            return gate("GET", "/__state")
        except OSError:
            continue
    raise SystemExit("the gate did not start")


class World:
    def __init__(self, name, category, site="studio", mailbox=None, files=None, documents=None, vision=None, visual=None, approval="http", desk=False, env=None):
        start_gate()
        self.data = SCRATCH / name
        self.env = dict(os.environ, KERNEL_MODEL_ADDR=f"127.0.0.1:{PORT}", KERNEL_MODEL="qwen4", **(env or {}))
        if approval == "http":
            self.env["KERNEL_APPROVAL_TEST"] = "1"
        if mailbox:
            self.env["KERNEL_MAILBOX"] = str(mailbox)
        self.sh, args = str(REPO / "app/kernel.sh"), ["--data", str(self.data)]
        self.args = args
        if self.data.exists():
            subprocess.run([self.sh, "stop", *args], env=self.env, capture_output=True)
            if not (self.data / ".docket-kernel-scratch").exists():
                raise SystemExit(f"refusing to clear {self.data}: not a scratch directory")
            shutil.rmtree(self.data)
        # Imports make no generation; the mode is set to scripted until the daemon is up.
        gate("POST", "/__mode", {"real": False, "category": None})
        r = subprocess.run([self.sh, "start", *args, "--sample", "--actions", "--mail", "--web", "--site", site, "--workspace", *(["--vision", vision] if vision else []), *(["--desk"] if desk else [])], env=self.env, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(r.stdout + r.stderr)
        if visual is not None:
            d = self.data / ".kernel/records/portal-state"
            d.mkdir(parents=True, exist_ok=True)
            (d / "visual.json").write_text(json.dumps(visual))
        self.sock = str(self.data / ".kernel/d.sock")
        for path, text in (files or {}).items():
            p = self.data / "workspace" / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)
        if documents:
            d = SCRATCH / f"{name}-documents"
            shutil.rmtree(d, ignore_errors=True)
            d.mkdir(parents=True)
            for path, text in documents.items():
                (d / path).write_text(text)
            r = subprocess.run([str(REPO / "research/external-tech-eval/.venv/bin/python"), str(REPO / "app/kernel/chat.py"), "--socket", self.sock, "--import", str(d)],
                               env=self.env, capture_output=True, text=True)
            if r.returncode:
                raise SystemExit("document import failed: " + r.stdout[-500:] + r.stderr[-500:])
        self.mode({"real": os.environ.get("MODE") != "scripted", "category": category, "backend": "llamacpp", "upstream_model": "qwen4", "reasoning": "off"})

    def mode(self, m):
        gate("POST", "/__mode", m)

    def http(self, method, path, body=None):
        c = Unix(self.sock)
        c.request(method, path, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"} if body is not None else {})
        r = c.getresponse()
        raw = r.read()
        return r.status, json.loads(raw) if raw else {}

    def say(self, conv, said, channel="typed"):
        start = time.time()
        code, v = self.http("POST", "/v1/kernel/turns", {"conversation_id": conv, "utterance": said, "channel": channel})
        if code != 200:
            return {"status": "http", "answer": json.dumps(v), "s": 0, "notices": []}
        t = v["turn"]
        return {"said": said, "status": t["status"], "answer": t["answer"], "goal": (t.get("proposal") or {}).get("goal"), "proposal": t.get("proposal"),
                "tool": (t.get("action") or {}).get("tool"), "relation": t.get("relation"), "notices": v.get("notices", []), "calls": v.get("model_calls"), "s": round(time.time() - start, 2)}

    def tasks(self):
        return self.http("GET", "/v1/kernel/work")[1]

    def task(self, number):
        return next((t for t in self.tasks()["tasks"] if t["number"] == number), None)

    def until(self, number, states=("waiting_approval", "waiting_clarification", "completed", "failed", "cancelled", "interrupted", "outcome_unknown"), limit=90):
        end = time.time() + limit
        while time.time() < end:
            t = self.task(number)
            if t and t["state"] in states:
                return t
            time.sleep(0.2)
        return self.task(number)

    def actions(self):
        return self.http("GET", "/v1/kernel/actions")[1].get("actions", [])

    def decide(self, action_id, what="approve"):
        a = next(a for a in self.actions() if a["id"] == action_id)
        return self.http("POST", f"/v1/kernel/actions/{action_id}/{what}", {"digest": a["digest"]} if what == "approve" else None)

    def sent(self):
        p = self.data / ".kernel/records/sim-mail/outbox.json"
        return json.loads(p.read_text())["sent"] if p.exists() else []

    def disk(self, path):
        p = self.data / "workspace" / path
        return p.read_text() if p.exists() else None

    def project(self, slug, site="studio"):
        p = self.data / f".kernel/records/portal-state/{site}.json"
        return json.loads(p.read_text())["projects"][slug] if p.exists() else None

    def stop(self):
        subprocess.run([self.sh, "stop", *self.args], env=self.env, capture_output=True)
        self.mode({"real": False, "category": None})
