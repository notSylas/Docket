#!/usr/bin/env python3
"""Memory and first-call latency of the two worker lifecycles, and an import with Docling while the worker stands by: release
`docketd`, the real Python worker, scratch folders, the model stand-in (no generation).

    cargo build --release -p docketd && PYTHON=.../bin/python $PYTHON scripts/qa/rust/lifecycle.py [--binary PATH] [--pdf PATH]
"""
import argparse, json, os, pathlib, shutil, sqlite3, statistics, sys, tempfile, time

HERE = pathlib.Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import baseline, e2e  # noqa: E402,E401

ROUNDS = 5
IDLE_MS = 3000


def timed(call):
    began = time.monotonic()
    out = call()
    return round((time.monotonic() - began) * 1000), out


def memory(service) -> dict:
    pids = baseline.descendants(service.proc.pid)
    return {**baseline.rounded(baseline.rss(service.proc.pid)), "child processes": len(pids)}


def alive(pid: int) -> bool:
    try:
        return pathlib.Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[0] != "Z"
    except OSError:
        return False


def ask(service):
    task = service.daemon.ask(e2e.QUESTION)
    assert (task.result or {}).get("abstained") is False, (task.state, task.result)


def stood_by(service):
    service.until("the worker was not stopped", lambda: service.daemon.status()["worker"].get("standby"), 60)
    service.until("processes remain", lambda: not baseline.descendants(service.proc.pid), 30)


def boot_recovery(service) -> dict:
    """The Python process the daemon runs at boot in either lifecycle: `import-run --recover-only`, which exits."""
    began, peak, seen = time.monotonic(), 0.0, False
    while True:
        running = 0.0
        for pid in baseline.descendants(service.proc.pid):
            try:
                if b"--recover-only" in pathlib.Path(f"/proc/{pid}/cmdline").read_bytes():
                    status = pathlib.Path(f"/proc/{pid}/status").read_text()
                    running += int(status.split("VmRSS:")[1].split()[0]) / 1024
                    seen = True
            except (OSError, IndexError):
                continue
        peak = max(peak, running)
        if seen and not running:
            return {"gone_after_ms": round((time.monotonic() - began) * 1000), "peak_mib": round(peak, 1)}
        assert time.monotonic() - began < 60, "the boot recovery was not seen to end"
        time.sleep(0.01)


def stored(data: pathlib.Path, words: str) -> bool:
    for path in data.rglob("*"):
        if not path.is_file() or path.read_bytes()[:15] != b"SQLite format 3":
            continue
        db = sqlite3.connect(f"file:{path}?mode=ro", uri=True)
        for (table,) in db.execute("select name from sqlite_master where type='table'").fetchall():
            try:
                rows = db.execute(f'select * from "{table}"')
                if any(words.lower() in str(value).lower() for row in rows for value in row):
                    return True
            except sqlite3.DatabaseError:
                continue
    return False


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--binary", default=str(e2e.ROOT / "target/release/docketd"))
    parser.add_argument("--pdf", help="also import this PDF (parsed by Docling) while the worker stands by")
    parser.add_argument("--expect", help="text the imported PDF must yield, e.g. words only OCR can read")
    args = parser.parse_args()
    binary = pathlib.Path(args.binary)
    base = pathlib.Path(tempfile.mkdtemp(prefix="dk-life-"))
    model = e2e.Planner()
    report = {}
    try:
        service = e2e.Service(base, binary, "python", model, pass_through=False)
        (base / "worker.sh").write_text(f"#!/bin/sh\nexec {sys.executable} -m docket \"$@\"\n")
        with service:
            service.load()
        for lifecycle in ("always", "on_demand"):
            service.env.update(DOCKET_WORKER_LIFECYCLE=lifecycle, DOCKET_WORKER_IDLE_MS=str(IDLE_MS))
            rows = []
            for _ in range(ROUNDS):
                row = {}
                with service:
                    row["daemon_ready_ms"] = round(service.startup * 1000)
                    row["boot_recovery"] = boot_recovery(service)
                    time.sleep(1)
                    row["at boot"] = memory(service)
                    if lifecycle == "on_demand":
                        assert not baseline.descendants(service.proc.pid), "something started the worker"
                    row["first_question_ms"] = timed(lambda: ask(service))[0]
                    row["warm_question_ms"] = timed(lambda: ask(service))[0]
                    time.sleep(1)
                    row["running idle"] = memory(service)
                    if lifecycle == "on_demand":
                        started = baseline.descendants(service.proc.pid)
                        stood_by(service)
                        assert not any(alive(pid) for pid in started)
                        row["after idle stop"] = memory(service)
                        row["first_sources_after_stop_ms"] = timed(
                            lambda: service.daemon.request("GET", "/v1/sources"))[0]
                        stood_by(service)
                        row["first_question_after_stop_ms"] = timed(lambda: ask(service))[0]
                    stopping = baseline.descendants(service.proc.pid)
                assert not any(alive(pid) for pid in stopping), "left running after shutdown"
                rows.append(row)
            report[lifecycle] = summarise(rows)
        if args.pdf:
            service.env.update(HF_HOME=os.path.expanduser("~/.cache/huggingface"))
            copy = base / "scanned.pdf"
            shutil.copy(args.pdf, copy)
            with service:
                boot_recovery(service)
                code, body = service.daemon.request("POST", "/v1/imports", {"paths": [str(copy)]})
                assert code in (200, 202), body
                done = service.until("the import did not finish", lambda: (
                    state := service.daemon.request("GET", f"/v1/imports/{body['import_id']}")[1])["state"] in
                    ("succeeded", "partial", "failed") and state, 300)
                report["pdf import while standing by"] = {
                    "state": done["state"], "files": done["files"],
                    "worker_stayed_down": service.daemon.status()["worker"].get("standby", False),
                    # words that exist only as pixels in a scanned page, found in the stored passages (None: none looked for)
                    "found_in_library": args.expect and stored(base / "data", args.expect),
                    "worker_then_reads_it": (service.daemon.request("GET", "/v1/documents?query=scanned")[1])["total"]}
    finally:
        model.close()
        shutil.rmtree(base, ignore_errors=True)
    print(json.dumps(report, indent=1))
    return 0


def summarise(rows: list[dict]) -> dict:
    out = {}
    for key, value in rows[0].items():
        if isinstance(value, dict):
            out[key] = {name: statistics.median(r[key][name] for r in rows) for name in value}
        else:
            out[key] = statistics.median(r[key] for r in rows)
    return out


if __name__ == "__main__":
    sys.exit(main())
