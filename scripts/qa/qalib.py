"""Shared contract for the Docket QA harness.

A suite is scripts/qa/suites/<name>.py, run as `python3 <file> --out RUN_DIR`.
It records cases with Suite.case() and checklist evidence with Suite.checklist(),
then calls Suite.finish(), which writes RUN_DIR/<name>/results.json.
"""
import argparse, contextlib, fcntl, hashlib, json, os, pathlib, re, subprocess, tempfile, time

ROOT = pathlib.Path(__file__).resolve().parents[2]
CASE_STATUS = ("PASS", "FAIL", "SKIP", "BLOCKED")
ITEM_STATUS = ("AUTOMATED PASS", "AUTOMATED FAIL", "PARTIALLY AUTOMATED", "HUMAN REQUIRED", "BLOCKED")
EVIDENCE = ("static", "deterministic", "scripted-model", "real-model", "virtual-device")
GPU_LOCK = "/tmp/docket-qa-gpu.lock"

# Workers on scripts/alpha append every model call to the generation ledger. Stand-in
# model traffic must never land there, so child processes log to a scratch file unless
# a real-model run names the ledger explicitly.
os.environ.setdefault("ALPHA_GEN_LOG", os.path.join(tempfile.gettempdir(), "docket-qa-standin-calls.jsonl"))


def counts(text: str, code) -> tuple[str, int, int]:
    """A test tool's own tally as (text, tests performed, tests it reported as skipped or ignored)."""
    if rust := re.findall(r"test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored", text):
        passed, failed, ignored = (sum(int(r[i]) for r in rust) for i in range(3))
        return f"{passed} passed, {failed} failed, {ignored} ignored", passed, ignored
    if node := re.search(r"(?m)^\S+ pass (\d+)\n\S+ fail (\d+)", text):
        skipped = sum(int(n) for n in re.findall(r"(?m)^\S+ (?:skipped|todo) (\d+)", text))
        return f"{node[1]} passed, {node[2]} failed" + (f", {skipped} skipped" if skipped else ""), int(node[1]), skipped
    if unit := re.search(r"(?m)^Ran (\d+) tests? in", text):
        found = re.search(r"(?m)^(?:OK|FAILED) \(.*?skipped=(\d+)", text)
        skipped = int(found[1]) if found else 0
        ran = int(unit[1]) - skipped
        tally = f"{ran} passed" + (f", {skipped} skipped" if skipped else "") if code == 0 else f"{unit[1]} ran"
        return tally, ran, skipped
    found = re.findall(r"(\d+) (passed|failed|skipped|errors?)\b", "\n".join(text.splitlines()[-40:]))
    ran = sum(int(n) for n, w in found if w == "passed") or len(re.findall(r"(?m)^(?:ok\b|PASS\b)", text))
    return ", ".join(f"{n} {w}" for n, w in found), ran, sum(int(n) for n, w in found if w == "skipped")


def candidate_identity(root=ROOT) -> dict:
    """The exact code under test: the commit and, when the tree differs from it, a hash of the differences."""
    git = lambda *a: subprocess.run(["git", "-C", str(root), *a], capture_output=True).stdout
    changed = git("diff", "HEAD", "--binary")
    untracked = git("ls-files", "-o", "--exclude-standard", "-z", "--", "agent", "scripts", "config")
    for name in sorted(filter(None, untracked.split(b"\0"))):
        path = pathlib.Path(root) / os.fsdecode(name)
        changed += name + (path.read_bytes() if path.is_file() else b"")
    return {"commit": git("rev-parse", "HEAD").decode().strip(),
            "changes_sha256": hashlib.sha256(changed).hexdigest() if changed else None}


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
        identity = candidate_identity()
        data = dict(suite=self.name, commit=identity["commit"], candidate=identity, started=self.started, seconds=round(time.time() - self.started, 2),
                    cases=self.cases, checklist=self.items, metrics=self.metrics)
        (self.dir / "results.json").write_text(json.dumps(data, indent=2))
        failed = sum(c["status"] == "FAIL" for c in self.cases)
        print(f"{self.name}: {len(self.cases)} cases, {failed} failed -> {self.dir/'results.json'}")
        raise SystemExit(1 if failed else 0)
