#!/usr/bin/env python3
"""Agent-kernel turns (`POST /v1/kernel/turns`, set up as `./docket start` sets the service up) with no Python worker.

The sample documents are imported by the Python import process. `docketd` then runs with the kernel and its resolver on,
`DOCKET_QUERY_EXECUTION=rust` and `DOCKET_WORKER_LIFECYCLE=on_demand`; every Python launch is logged, so a worker started
for a turn is seen. The model is the QA stand-in: no generation reaches a real model and embeddings are hashed vectors.
`--execution python` runs the same turns through the worker for comparison; its first question is refused there, because
the stand-in cannot plan the table request the worker's engine puts to it.

    DOCKET_TEST_DOCKETD=... agent/python/.venv/bin/python scripts/qa/rust/kernel_e2e.py [--execution rust|python]
"""
import argparse, json, pathlib, shutil, sys, tempfile

import e2e  # the scratch daemon and stand-in model of the rust_execution check
from tests.isolation import development_docketd

DOCS = e2e.ROOT / "scripts/alpha/sample-docs"
# The handbook is a PDF there, and reading one needs layout models an isolated home does not have; its text stands in.
HANDBOOK = ("Harbor Lane Bakery Staff Handbook.\n\nThe bakery opens at 6:30 in the morning and closes at 3:00 in the "
            "afternoon.\n\nEvery employee receives 18 days of paid leave per year.\n\nOvens must be cleaned at the end of "
            "every shift. Any burn injury must be reported to the shift lead within 2 hours.\n")
CHAT = "Hello, how are you today?"
# (name, what is said, the goal the stand-in reads in it, what the answer must contain)
TURNS = [
    ("question", "How many days of annual leave do staff get?", "ask_documents", "18"),
    ("total", "What is the total Daily Units on the menu?", "ask_documents", "157"),
    ("listing", "Which documents are in my library?", "list_documents", "Staff-Handbook.txt"),
    ("chat", CHAT, "chat", "doing well"),
    ("knowledge", "What is a sourdough starter?", "chat", "doing well"),
    ("covered_chat", "What is the notice period in the supplier agreement?", "chat", "45"),
    ("notable", "What is interesting in my files?", "observe_documents", "highest"),
    ("next", "Which file should I read next?", "observe_documents:recommendation", ""),
]


class Model(e2e.Planner):
    """Also answers the kernel's reading of a turn, and plans the sum over the offered table's Daily Units."""

    def __init__(self):
        scripted = e2e.scripted_model.scripted_answer  # before the parent's sum over any "Units" table
        super().__init__()

        def answer(prompt):
            if "CONTEXT: {" in prompt:
                for _, said, goal, _ in TURNS:
                    if prompt.rstrip().endswith(said):
                        goal, _, objective = goal.partition(":")
                        return json.dumps({"gist": said, "goal": goal, "item": "", "property": "none", "replaces": False,
                                           "text": "I am doing well." if goal == "chat" else said, "value": objective})
            if "total Daily Units" in prompt and "T1" in prompt:
                return json.dumps({"operation": "sum", "table": "T1", "column": "Daily Units", "filters": []})
            return scripted(prompt)

        e2e.scripted_model.scripted_answer = answer


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--execution", default="rust", choices=("rust", "python"))
    parser.add_argument("--keep", help="keep the scratch folder here")
    args = parser.parse_args()
    binary = development_docketd()
    if binary is None:
        print("no usable development build", file=sys.stderr)
        return 2
    base = pathlib.Path(args.keep or tempfile.mkdtemp(prefix="dk-kernel-e2e-"))
    base.mkdir(parents=True, exist_ok=True)
    model = Model()
    report = {"execution": args.execution, "turns": {}}
    try:
        launches, worker = base / "launches.log", base / "worker.sh"

        def service(kernel):
            made = e2e.Service(base, binary, "python", model, pass_through=False)
            worker.write_text(worker.read_text().replace("#!/bin/sh\n", f'#!/bin/sh\necho "$@" >> {launches}\n', 1))
            launches.write_text("")
            if kernel:
                address = model.url.removeprefix("http://")
                made.env.update(
                    DOCKET_WORKER_LIFECYCLE="on_demand", DOCKET_QUERY_EXECUTION=args.execution,
                    DOCKET_QUERY_MODEL_ADDR=address, DOCKET_KERNEL="on", DOCKET_KERNEL_DIR=str(base / "kernel"),
                    DOCKET_KERNEL_INTERPRET="on", DOCKET_KERNEL_COGNITION="on", DOCKET_KERNEL_MODEL_ADDR=address)
            return made

        with service(False) as importer:
            handbook = base / "Staff-Handbook.txt"
            handbook.write_text(HANDBOOK)
            paths = sorted(str(p) for p in DOCS.iterdir() if p.suffix != ".pdf") + [str(handbook)]
            code, body = importer.daemon.request("POST", "/v1/imports", {"paths": paths})
            assert code in (200, 202), body
            imported = importer.until("the import did not finish", lambda: (
                state := importer.daemon.request("GET", f"/v1/imports/{body['import_id']}")[1])["state"] in
                ("succeeded", "partial", "failed") and state)
            assert imported["state"] == "succeeded", imported
        with service(True) as running:
            seen = 0
            for name, said, _, expected in TURNS:
                code, body = running.daemon.request(
                    "POST", "/v1/kernel/turns", {"utterance": said, "conversation_id": name})
                assert code == 200, (code, body)
                turn = body["turn"]
                started = launches.read_text().split("\n")[:-1]
                report["turns"][name] = {
                    "status": turn["status"], "answer": turn["answer"], "notes": turn.get("notes"),
                    "expected_present": expected in turn["answer"], "launches": started[seen:],
                }
                seen = len(started)
            # "My files" with one document selected: nothing of any other may be analysed.
            listed = running.daemon.request("GET", "/v1/documents")[1]["documents"]
            menu = next(d["document_id"] for d in listed if d["name"] == "Harbor-Menu-Prices.csv")
            turn = running.daemon.request("POST", "/v1/kernel/turns", {
                "utterance": "What is interesting in my files?", "conversation_id": "selected", "documents": [menu]})[1]["turn"]
            report["turns"]["selected"] = {
                "status": turn["status"], "answer": turn["answer"], "notes": turn.get("notes"),
                "expected_present": "Harbor-Menu-Prices.csv" in turn["answer"] and "Harbor-Sales" not in turn["answer"],
                "launches": launches.read_text().split("\n")[:-1][seen:],
            }
            report["worker_status"] = running.daemon.status()["worker"]
    finally:
        model.close()
    print(json.dumps(report, indent=1))
    turns = report["turns"].values()
    ok = all(t["status"] == "answered" and t["expected_present"] for t in turns)
    if args.execution == "rust":
        ok = ok and not any(t["launches"] for t in turns)
    print("PASS" if ok else "FAIL", file=sys.stderr)
    if ok and not args.keep:
        shutil.rmtree(base, ignore_errors=True)
    else:
        print(f"scratch folder: {base}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
