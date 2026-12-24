"""Shared contract for the Docket QA harness.

A suite is tooling/qa/suites/<name>.py, run as `python3 <file> --out RUN_DIR`.
It records cases with Suite.case() and checklist evidence with Suite.checklist(),
then calls Suite.finish(), which writes RUN_DIR/<name>/results.json.
"""
import argparse, contextlib, fcntl, json, os, pathlib, subprocess, tempfile, time

ROOT = pathlib.Path(__file__).resolve().parents[2]
CASE_STATUS = ("PASS", "FAIL", "SKIP", "BLOCKED")
ITEM_STATUS = ("AUTOMATED PASS", "AUTOMATED FAIL", "PARTIALLY AUTOMATED", "HUMAN REQUIRED", "BLOCKED")
EVIDENCE = ("static", "deterministic", "scripted-model", "real-model", "virtual-device")
GPU_LOCK = "/tmp/docket-qa-gpu.lock"

# Workers on tooling/alpha append every model call to the generation ledger. Stand-in
# model traffic must never land there, so child processes log to a scratch file unless
# a real-model run names the ledger explicitly.
os.environ.setdefault("ALPHA_GEN_LOG", os.path.join(tempfile.gettempdir(), "docket-qa-standin-calls.jsonl"))


@contextlib.contextmanager
def gpu_lock():
    """Hold while anything loads a model on the GPU: one GPU workload at a time."""
    with open(GPU_LOCK, "w") as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        yield


class Suite:
    def __init__(self, name, argv=None):
        parser = argparse.ArgumentParser()
        parser.add_argument("--out", required=True)
        args, self.extra = parser.parse_known_args(argv)
        self.name = name
        self.dir = pathlib.Path(args.out).resolve() / name
        self.dir.mkdir(parents=True, exist_ok=True)
        self.cases, self.items, self.metrics, self.started = [], [], [], time.time()

    def case(self, case_id, title, status, evidence, detail="", seconds=None, artifacts=()):
        """artifacts are paths inside self.dir (screenshots, audio, logs)."""
        assert status in CASE_STATUS, status
        assert evidence in EVIDENCE, evidence
        self.cases.append(dict(id=case_id, title=title, status=status, evidence=evidence, detail=detail,
                               seconds=seconds, artifacts=[os.path.relpath(a, self.dir) for a in artifacts]))

    def checklist(self, item_id, status, note, case_ids=()):
        """item_id is V1..V14 or D1..D9 from checklist.json; note says what is still not covered."""
        assert status in ITEM_STATUS, status
        self.items.append(dict(id=item_id, status=status, note=note, cases=list(case_ids)))

    def metric(self, name, value, unit, state="", n=1):
        """state is 'cold', 'warm' or ''."""
        self.metrics.append(dict(name=name, value=value, unit=unit, state=state, n=n))

    def finish(self):
        head = subprocess.run(["git", "-C", str(ROOT), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        data = dict(suite=self.name, commit=head, started=self.started, seconds=round(time.time() - self.started, 2),
                    cases=self.cases, checklist=self.items, metrics=self.metrics)
        (self.dir / "results.json").write_text(json.dumps(data, indent=2))
        failed = sum(c["status"] == "FAIL" for c in self.cases)
        print(f"{self.name}: {len(self.cases)} cases, {failed} failed -> {self.dir/'results.json'}")
        raise SystemExit(1 if failed else 0)
