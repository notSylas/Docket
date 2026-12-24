#!/usr/bin/env python3
"""Light resource and latency baseline of the service as it is: release `docketd`, the Python worker, scratch folders, the model
stand-in (no generation; embeddings are hashed vectors, so neither model time nor Ollama's memory is in any figure).

    cargo build --release -p docketd && agent/python/.venv/bin/python scripts/qa/rust/baseline.py
"""
import json, os, pathlib, shutil, statistics, sys, tempfile, threading, time

HERE = pathlib.Path(__file__).resolve()
sys.path.insert(0, str(HERE.parent))
import e2e  # noqa: E402

ROUNDS = 10
STARTS = 5


def descendants(root: int) -> list[int]:
    parents = {}
    for stat in pathlib.Path("/proc").glob("[0-9]*/stat"):
        try:
            parents[int(stat.parent.name)] = int(stat.read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, ValueError, IndexError):
            continue
    found, frontier = [], [root]
    while frontier:
        frontier = [pid for pid, parent in parents.items() if parent in frontier]
        found += frontier
    return found


def rss(root: int) -> dict[str, float]:
    """MiB of the service's processes by kind."""
    out = {"docketd": 0.0, "python worker": 0.0, "docketd execute": 0.0}
    for pid in [root, *descendants(root)]:
        try:
            command = pathlib.Path(f"/proc/{pid}/cmdline").read_bytes().replace(b"\0", b" ")
            kib = int(next(line for line in pathlib.Path(f"/proc/{pid}/status").read_text().splitlines()
                           if line.startswith("VmRSS:")).split()[1])
        except (OSError, StopIteration):
            continue
        if pid == root:
            out["docketd"] += kib / 1024
        elif b"-m docket" in command:
            out["python worker"] += kib / 1024
        elif command.rstrip().endswith(b"docketd execute"):
            out["docketd execute"] += kib / 1024
    return out


def measure(binary: pathlib.Path, mode: str) -> dict:
    base = pathlib.Path(tempfile.mkdtemp(prefix="dk-base-"))
    model = e2e.Planner()
    try:
        service = e2e.Service(base, binary, mode, model, pass_through=False)
        with service:
            service.load()
        starts = []
        for _ in range(STARTS):  # restarts over the already indexed library
            with service:
                starts.append(service.startup)
        with service:
            time.sleep(2)
            idle = rss(service.proc.pid)
            peak, stop = dict(idle), threading.Event()

            def sample():
                while not stop.wait(0.02):
                    for name, value in rss(service.proc.pid).items():
                        peak[name] = max(peak[name], value)

            sampler = threading.Thread(target=sample)
            sampler.start()
            questions = {}
            try:
                for name, question in (("table sum", e2e.QUESTION), ("prose figure", e2e.PROSE_QUESTION)):
                    rows = []
                    for turn in range(ROUNDS + 1):
                        calls, embeds = model.generations, model.embeds
                        began = time.monotonic()
                        task = service.daemon.ask(question)
                        wall = (time.monotonic() - began) * 1000
                        result = task.result or {}
                        assert result.get("abstained") is False, (name, task.state, result)
                        timings = result.get("timings") or {}
                        if turn == 0:
                            first = wall  # loads the worker's lazy imports
                            continue
                        rows.append({"end_to_end_ms": wall, "worker_ms": 1000 * timings.get("total_s", 0),
                                     "phases_ms": {k: 1000 * v for k, v in (timings.get("by_phase") or {}).items()},
                                     "model_calls": model.generations - calls, "embed_calls": model.embeds - embeds})
                    questions[name] = summarise(first, rows)
            finally:
                stop.set()
                sampler.join()
        return {"startup_s": round(statistics.median(starts), 2), "idle_mib": rounded(idle), "peak_mib": rounded(peak),
                "questions": questions}
    finally:
        model.close()
        shutil.rmtree(base, ignore_errors=True)


def rounded(values: dict) -> dict:
    return {k: round(v, 1) for k, v in values.items()}


def summarise(first: float, rows: list[dict]) -> dict:
    median = lambda key: statistics.median(r[key] for r in rows)  # noqa: E731
    phases = {name: statistics.median(r["phases_ms"].get(name, 0) for r in rows) for r in rows for name in r["phases_ms"]}
    return {"first_ms": round(first), "end_to_end_ms": round(median("end_to_end_ms"), 1), "worker_ms": round(median("worker_ms"), 1),
            "outside_worker_ms": round(statistics.median(r["end_to_end_ms"] - r["worker_ms"] for r in rows), 1),
            "phases_ms": {k: round(v, 2) for k, v in sorted(phases.items())},
            "model_calls": median("model_calls"), "embed_calls": median("embed_calls")}


def main() -> int:
    binary = e2e.ROOT / "target/release/docketd"
    if not binary.is_file() or b"DOCKET_ISOLATED" not in binary.read_bytes():
        print("build first: cargo build --release -p docketd", file=sys.stderr)
        return 2
    print(json.dumps({mode: measure(binary, mode) for mode in ("python", "rust")}, indent=1))
    return 0


if __name__ == "__main__":
    sys.exit(main())
