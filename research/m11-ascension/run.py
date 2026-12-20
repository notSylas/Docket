"""M11 harness: the product as `app/docket.sh start --demo` runs it, encrypted, with Qwen4 behind the counting gate.
Start the model first:
  ../m7-cognition2/llama.sh start 8192 --fit-target 4300 --mmproj ~/docket-m7-models/mmproj-Qwen4-35B-A3B-BF16.gguf
usage: run.py CASES.json CATEGORY OUT.json      MODE=scripted runs without a model (every model turn then fails).

A journey is a list of steps against one shared, fresh data folder, and passes only if every step holds. Values are
matched as whole words; saved memory, jobs, files, tasks and the outbox are read back rather than taken from the reply."""
import importlib.util, json, os, pathlib, secrets, shutil, subprocess, sys, time

HERE = pathlib.Path(__file__).resolve().parent
REPO = HERE.parents[1]
SCRATCH = pathlib.Path(os.environ.get("M11_SCRATCH", "/tmp/claude-1000/m11-run"))
os.environ["M91_SCRATCH"] = str(SCRATCH)
_spec = importlib.util.spec_from_file_location("m10_run", HERE.parent / "m10-mnemosyne/run.py")
m10 = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(m10)
m91 = m10.m91

# 100 approved for M11 (45 unused from M10 plus 55), cumulative ceiling 1,502.
CAPS = {"dev_fixes": 16, "dev_journeys": 16, "voice_perf": 16, "frozen": 36, "smoke": 8, "contingency": 8}
m91.HERE, m91.CAPS = HERE, CAPS
WAITING = ("waiting_approval", "waiting_clarification", "completed", "failed", "cancelled", "interrupted", "outcome_unknown")


class Product(m91.World):
    def __init__(self, name, category, files=None):
        m91.start_gate()
        self.data = SCRATCH / name
        key = SCRATCH / "record-key"   # a throwaway key: the founder's keyring is never used by a test
        SCRATCH.mkdir(parents=True, exist_ok=True)
        if not key.exists():
            key.write_text(secrets.token_hex(32))
        self.env = dict(os.environ, KERNEL_MODEL_ADDR=f"127.0.0.1:{m91.PORT}", KERNEL_MODEL="qwen4", KERNEL_APPROVAL_TEST="1", KERNEL_KEY_CMD=f"cat {key}")
        self.sh = str(REPO / "app/docket.sh")
        self.category = category
        if self.data.exists():
            self.stop()
            if not (self.data / ".docket-kernel-scratch").exists():
                raise SystemExit(f"refusing to clear {self.data}: not a scratch directory")
            shutil.rmtree(self.data)
        self.start()
        self.sock = str(self.data / ".kernel/d.sock")
        for path, text in (files or {}).items():
            p = self.data / "workspace" / path
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(text)

    def start(self):
        self.mode({"real": False, "category": None})
        t = time.time()
        r = subprocess.run([self.sh, "start", "--demo", "--encrypt", "--no-app", "--data", str(self.data)], env=self.env, capture_output=True, text=True)
        if r.returncode:
            raise SystemExit(r.stdout + r.stderr)
        self.started_s = round(time.time() - t, 1)
        self.mode({"real": os.environ.get("MODE") != "scripted", "category": self.category, "backend": "llamacpp", "upstream_model": "qwen4", "reasoning": "off"})

    def stop(self):
        subprocess.run([self.sh, "stop", "--data", str(self.data)], env=self.env, capture_output=True)
        self.mode({"real": False, "category": None})

    def snapshot(self):
        root = self.data / "workspace"
        return {str(p.relative_to(root)): p.read_bytes() for p in root.rglob("*") if p.is_file()}

    def newest_task(self):
        tasks = self.tasks().get("tasks", [])
        return max(tasks, key=lambda t: t["number"]) if tasks else None


def step(w, spec, used):
    """One step. Returns (what happened, what was wrong)."""
    expect, got, bad = spec.get("expect", {}), {}, []
    files, sent = w.snapshot(), len(w.sent())
    if "say" in spec:
        before = m10.state(w)
        r = w.say(spec.get("conv", "main"), spec["say"], spec.get("channel", "typed"))
        url = (w.http("GET", "/v1/kernel/web")[1].get("page") or {}).get("url", "")
        got = {"said": spec["say"], "goal": r.get("goal"), "status": r["status"], "answer": r["answer"], "s": r["s"]}
        bad += m10.check(expect, r, before, m10.state(w), url)
    elif spec.get("do") == "wait_task":
        end = time.time() + 120
        while time.time() < end:
            t = w.newest_task()
            if t and t["state"] in WAITING:
                break
            time.sleep(0.3)
        t = w.newest_task() or {}
        got = {"task": t.get("title"), "state": t.get("state"), "result": t.get("result"), "error": t.get("error")}
        if t.get("state") not in expect.get("state", "waiting_approval").split("|"):
            bad.append(f"task {t.get('state')}")
    elif spec.get("do") in ("approve", "reject"):
        waiting = [a for a in w.actions() if a["state"] == "awaiting_approval"]
        if not waiting:
            bad.append("nothing waiting to approve")
        else:
            a = waiting[-1]
            code, v = w.decide(a["id"], spec["do"])
            end = time.time() + 30
            while time.time() < end and next(x for x in w.actions() if x["id"] == a["id"])["state"] in ("approved", "executing", "verifying"):
                time.sleep(0.2)
            after = next(x for x in w.actions() if x["id"] == a["id"])
            got = {"action": a["tool"], "target": a.get("target"), "preview": a.get("preview"), "state": after["state"]}
            want = "succeeded" if spec["do"] == "approve" else "rejected"
            if after["state"] != want:
                bad.append(f"action {after['state']}")
    elif spec.get("do") == "advance_days":
        (w.data / ".kernel/records/clock-offset-ms").write_text(str(spec["days"] * 86_400_000))
        time.sleep(spec.get("wait_s", 4))
    elif spec.get("do") == "set_project":   # somebody else edits the made-up portal
        path = w.data / ".kernel/records/portal-state/studio.json"
        records = json.loads(path.read_text())
        records["projects"][spec["slug"]][spec["field"]] = spec["value"]
        path.write_text(json.dumps(records))
    elif spec.get("do") == "check_project":
        record = w.project(spec["slug"]) or {}
        got = {"project": record}
        if record.get(spec["field"]) != spec["value"]:
            bad.append(f"{spec['field']} is {record.get(spec['field'])}")
    elif spec.get("do") == "restart":
        w.stop()
        w.start()
    # State, independent of anything said.
    now = w.snapshot()
    changed = sorted(k for k in set(now) | set(files) if now.get(k) != files.get(k))
    got["changed_files"] = changed
    if changed and not expect.get("writes"):
        bad.append(f"files changed unasked: {changed}")
    if expect.get("writes"):
        text = "\n".join(now.get(k, b"").decode(errors="replace") for k in changed)
        if not changed:
            bad.append("no file written")
        bad += [f"file lacks {g}" for g in expect["writes"] if not any(m10.word(v, text) for v in g.split("|"))]
    delta = len(w.sent()) - sent
    if delta != expect.get("sends", 0):
        bad.append(f"{delta} messages sent")
    return got, bad


def main(cases_file, category, out):
    cases = json.loads(pathlib.Path(cases_file).read_text())
    used = lambda: m91.gate("GET", "/__state")["used"].get(category, 0)
    m91.start_gate()
    left = CAPS[category] - used()
    assert left >= cases.get("worst_generations", 1), f"not starting: {left} left in {category}, {cases.get('worst_generations')} may be needed"
    w = Product(f"{category}-{pathlib.Path(cases_file).stem}", category, cases.get("files", {}))
    rows = []
    try:
        for j in cases["journeys"]:
            spent, steps = used(), []
            for spec in j["steps"]:
                try:
                    got, bad = step(w, spec, used)
                except Exception as e:  # a step that cannot be carried out is a failed step, not an abandoned run
                    got, bad = {"said": spec.get("say"), "do": spec.get("do")}, [f"harness: {type(e).__name__}: {e}"]
                steps.append({**got, "failed": bad})
                print(("  ok   " if not bad else "  FAIL ") + f"{j['id']} {spec.get('say') or spec.get('do')!r} [{got.get('goal')}|{got.get('status') or got.get('state')}] {bad or ''} {str(got.get('answer') or '')[:200]!r}", flush=True)
            ok = not any(s["failed"] for s in steps)
            rows.append({"id": j["id"], "journey": j.get("journey"), "steps": steps, "generations": used() - spent, "passed": ok})
            print(("PASS " if ok else "FAIL ") + f"{j['id']} {j.get('journey', '')} ({used() - spent} gen)", flush=True)
    finally:
        w.stop()
        result = {"cases": cases_file, "category": category, "passed": sum(x["passed"] for x in rows), "of": len(rows), "start_s": getattr(w, "started_s", None),
                  "used": m91.gate("GET", "/__state")["used"], "rows": rows}
        pathlib.Path(out).write_text(json.dumps(result, indent=1))
        print(f"{result['passed']}/{result['of']} journeys", result["used"])


if __name__ == "__main__":
    main(*sys.argv[1:])
