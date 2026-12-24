#!/usr/bin/env python3
"""Questions over already indexed documents, answered by `docketd` itself with no Python worker, in scratch folders.

The documents are imported by the Python import process (that stays Python). The daemon then runs with
`DOCKET_QUERY_EXECUTION=rust` and `DOCKET_WORKER_LIFECYCLE=on_demand`; every Python launch is written to a log, so a worker
started for a question is seen. `--execution python` asks the same questions through the worker for comparison. The model is
the QA stand-in: no generation reaches a real model.

    DOCKET_TEST_DOCKETD=... agent/python/.venv/bin/python scripts/qa/rust/native_e2e.py [--execution rust|python]
"""
import argparse, json, pathlib, shutil, sys, tempfile

import e2e  # the scratch daemon, documents and stand-in model of the rust_execution check
from tests.isolation import development_docketd

QUESTIONS = {
    "table": (e2e.QUESTION, "245"),
    "prose": ("What was the North region revenue?", "1,100"),
    # Known gap, reported but not required: the planner stops at a CSV with a Revenue column although a text file answers.
    "derived": (e2e.PROSE_QUESTION, "3,400"),
}


def memory_kib(pid, field):
    for line in pathlib.Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith(field + ":"):
            return int(line.split()[1])
    return 0


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution", default="rust", choices=("rust", "python"))
    parser.add_argument("--keep", help="keep the scratch folder here")
    args = parser.parse_args()
    binary = development_docketd()
    if binary is None:
        print("no usable development build", file=sys.stderr)
        return 2
    base = pathlib.Path(args.keep or tempfile.mkdtemp(prefix="dk-native-e2e-"))
    base.mkdir(parents=True, exist_ok=True)
    model = e2e.Planner()
    report = {"execution": args.execution, "answers": {}}
    try:
        service = e2e.Service(base, binary, "python", model, pass_through=False)
        launches, worker = base / "launches.log", base / "worker.sh"
        worker.write_text(worker.read_text().replace("#!/bin/sh\n", f'#!/bin/sh\necho "$@" >> {launches}\n', 1))
        service.env.update(DOCKET_WORKER_LIFECYCLE="on_demand", DOCKET_QUERY_EXECUTION=args.execution,
                           DOCKET_QUERY_MODEL_ADDR=model.url.removeprefix("http://"))
        with service:
            service.load()
            report["launches_before_questions"] = launches.read_text().split("\n")[:-1]
            before = len(report["launches_before_questions"])
            for name, (question, expected) in QUESTIONS.items():
                calls = model.generations
                task = service.daemon.ask(question)
                result = task.result or {}
                report["answers"][name] = {
                    "state": task.state, "abstained": result.get("abstained"), "answer": result.get("answer"),
                    "expected_present": expected in (result.get("answer") or ""),
                    "citations": [c["chunk_id"][:16] for c in result.get("citations") or []],
                    "total_s": (result.get("timings") or {}).get("total_s"), "model_calls": model.generations - calls,
                    "events": [] if task.state == "succeeded" else task.events,
                }
            report["launches_for_questions"] = launches.read_text().split("\n")[:-1][before:]
            report["worker_status"] = service.daemon.status()["worker"]
            report["docketd_peak_mib"] = round(memory_kib(service.proc.pid, "VmHWM") / 1024, 1)
    finally:
        model.close()
    print(json.dumps(report, indent=1))
    answers = report["answers"]
    ok = all(a["state"] == "succeeded" and a["abstained"] is False and a["expected_present"] and a["citations"]
             for name, a in answers.items() if name != "derived")
    if args.execution == "rust":
        ok = ok and report["launches_for_questions"] == []
    print("PASS" if ok else "FAIL", file=sys.stderr)
    if ok and not args.keep:
        shutil.rmtree(base, ignore_errors=True)
    else:
        print(f"scratch folder: {base}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
