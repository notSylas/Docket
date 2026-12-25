#!/usr/bin/env python3
"""One document question through a running `docketd` and its worker with `rust_execution=rust`, in scratch folders.

Two questions: a sum over a table, and a figure in prose that no passage prints. The model is the QA stand-in
(`performance/scripted_model.py`) with a fixed plan and a fixed prose answer, so no generation reaches a model and nothing is counted in the real ledger. The worker is given a pass-through in front of
`docketd execute` that keeps each request and reply, so what the Rust core was asked and answered can be checked.

    agent/python/.venv/bin/python scripts/qa/rust/e2e.py [--mode rust|shadow|python] [--keep DIR]
"""
import argparse, json, os, pathlib, re, shutil, signal, subprocess, sys, tempfile, time

HERE = pathlib.Path(__file__).resolve()
ROOT = HERE.parents[3]
sys.path[:0] = [str(HERE.parents[1] / "performance"), str(ROOT / "agent/python"), str(ROOT / "agent/python/tests/e2e")]
import scripted_model  # noqa: E402
from tests.isolation import development_docketd  # noqa: E402

QUESTION = "What is the total Units in the orders table?"
PROSE_QUESTION = "What is the combined revenue of the North and South regions?"
PROSE = "Regional results.\n\nThe North region revenue was 1,100 pounds. The South region revenue was 2,300 pounds.\n"
CSV = "Company,Units,Revenue\nAcme,120,1200.50\nBeta,80,640.00\nCanto,45,310.25\n"


class Planner(scripted_model.Server):
    """Answers the table planner with a sum over the offered table's Units column."""

    def __init__(self):
        scripted = scripted_model.scripted_answer
        self.planned = []

        def answer(prompt):
            if "Units" in prompt and re.search(r"\bT1\b", prompt):
                plan = {"operation": "sum", "table": "T1", "column": "Units", "filters": []}
                self.planned.append(plan)
                return json.dumps(plan)
            label = re.search(r"\[regions\.txt #\w+\]", prompt)
            if PROSE_QUESTION in prompt and label:  # a figure no passage prints, with its working
                return ("The North region revenue was 1,100 and the South region revenue was 2,300, so the combined revenue "
                        f"is 3,400. {label[0]}")
            return scripted(prompt)

        scripted_model.scripted_answer = answer
        super().__init__(upstream=None)


class Service:
    """A real `docketd` and its worker over a scratch folder, with the model stand-in. `load` imports the two documents."""

    def __init__(self, base: pathlib.Path, binary: pathlib.Path, mode: str, model, pass_through: bool = True):
        (base / "home").mkdir(exist_ok=True)
        (base / "orders.csv").write_text(CSV)
        (base / "regions.txt").write_text(PROSE)
        traffic, shim, worker = base / "core", base / "execute.sh", base / "worker.sh"
        python = ROOT / "agent/python/.venv/bin/python"
        if not python.exists():  # a worktree has no environment of its own: the one running this script
            python = sys.executable
        shim.write_text(f"#!/bin/sh\ntee -a {traffic}.requests | {binary} execute | tee -a {traffic}.replies\n")
        # the daemon names its own binary for the worker; this wrapper puts the pass-through in front of it
        override = f"export DOCKET_RUST_EXECUTION_BIN={shim}\n" if pass_through else ""
        worker.write_text(f"#!/bin/sh\n{override}exec {python} -m docket \"$@\"\n")
        for script in (shim, worker):
            script.chmod(0o700)
        env = {k: v for k, v in os.environ.items() if not k.startswith(("DOCKET_", "ALPHA_", "XDG_"))}
        env.update(
            HOME=str(base / "home"), XDG_RUNTIME_DIR=str(base), PYTHONPATH=f"{ROOT}/scripts/alpha:{ROOT}/agent/python/src",
            DOCKET_ISOLATED="1", DOCKET_DATA_DIR=str(base / "data"), DOCKET_SOCKET=str(base / "d.sock"),
            DOCKET_WORKER_CMD=f"{worker} worker", DOCKET_IMPORT_CMD=f"{worker} import-run",
            DOCKET_EMBED_TOKENIZER="heuristic", DOCKET_RUST_EXECUTION=mode, DOCKET_HEALTH_INTERVAL_MS="0",
            OLLAMA_HOST=model.url, ALPHA_GEN_LOG=str(base / "standin-calls.jsonl"), HF_HUB_OFFLINE="1")
        import harness

        self.base, self.binary, self.env = base, binary, env
        self.daemon = harness.Daemon.__new__(harness.Daemon)  # its HTTP and event-stream client, on this socket
        self.daemon.sock = str(base / "d.sock")

    def __enter__(self):
        self.log = open(self.base / "docketd.log", "ab")
        began = time.monotonic()
        self.proc = subprocess.Popen([str(self.binary)], env=self.env, stdout=self.log, stderr=self.log, start_new_session=True)
        try:
            self.until("the worker did not come up", lambda: self.daemon.status()["worker"]["state"] == "up")
        except BaseException:
            self.__exit__()
            raise
        self.startup = time.monotonic() - began
        return self

    def __exit__(self, *exc):
        self.proc.terminate()
        try:
            self.proc.wait(15)
        except subprocess.TimeoutExpired:
            os.killpg(self.proc.pid, signal.SIGKILL)  # the group this script started
        self.log.close()

    def until(self, what, test, limit=120):
        end = time.monotonic() + limit
        while time.monotonic() < end:
            if self.proc.poll() is not None:
                break
            try:
                if (found := test()):
                    return found
            except OSError:
                pass
            time.sleep(0.02)
        raise RuntimeError(f"{what}: " + (self.base / "docketd.log").read_text(errors="replace")[-2000:])

    def load(self):
        code, body = self.daemon.request(
            "POST", "/v1/imports", {"paths": [str(self.base / "orders.csv"), str(self.base / "regions.txt")]})
        assert code in (200, 202), body
        imported = self.until("the import did not finish", lambda: (
            state := self.daemon.request("GET", f"/v1/imports/{body['import_id']}")[1])["state"] in
            ("succeeded", "partial", "failed") and state)
        assert imported["state"] == "succeeded", imported


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--mode", default="rust", choices=("rust", "shadow", "python"))
    parser.add_argument("--keep", help="keep the scratch folder here")
    args = parser.parse_args()
    binary = development_docketd()
    if binary is None:
        print("no usable development build: cargo build -p docketd", file=sys.stderr)
        return 2
    base = pathlib.Path(args.keep or tempfile.mkdtemp(prefix="dk-rust-e2e-"))
    base.mkdir(parents=True, exist_ok=True)
    model = Planner()
    try:
        with Service(base, binary, args.mode, model) as service:
            service.load()
            task = service.daemon.ask(QUESTION)
            result = task.result or {}
            prose = service.daemon.ask(PROSE_QUESTION)
            prose_result = prose.result or {}
    finally:
        model.close()
    traffic = base / "core"

    def read(suffix):
        path = pathlib.Path(f"{traffic}.{suffix}")
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    report = {
        "mode": args.mode, "docketd": str(binary), "state": task.state, "answer": result.get("answer"),
        "abstained": result.get("abstained"), "citations": result.get("citations"), "planned": model.planned,
        "prose": {"state": prose.state, "answer": prose_result.get("answer"), "abstained": prose_result.get("abstained"),
                  "citations": prose_result.get("citations")},
        "standin_model_requests": model.generations, "core_requests": read("requests"), "core_replies": read("replies"),
    }
    print(json.dumps(report, indent=1))
    answered = task.state == "succeeded" and result.get("abstained") is False and "245" in (result.get("answer") or "")
    cited = [c["chunk_id"] for c in result.get("citations") or []]
    computed = any(r.get("operation") == "sum" for r in report["core_requests"])
    derived = any(v["value"] == "3400" for r in report["core_replies"] for v in r.get("verified", []))
    proven = prose_result.get("abstained") is False and "3,400" in (prose_result.get("answer") or "")
    ok = (answered and proven and len(cited) == len(set(cited)) > 0
          and computed == derived == (args.mode != "python"))
    print("PASS" if ok else "FAIL", file=sys.stderr)
    if ok and not args.keep:
        shutil.rmtree(base, ignore_errors=True)
    else:
        print(f"scratch folder: {base}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
