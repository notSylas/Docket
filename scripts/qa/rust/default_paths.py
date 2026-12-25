#!/usr/bin/env python3
"""Which of the library operations start Python when the service runs as `./docket` starts it.

A real `docketd` with `DOCKET_QUERY_EXECUTION=rust` and an on-demand worker, over an empty scratch library. Every Python
launch is logged; each row of the report is what one operation started. The model is the QA stand-in: no generation reaches
a model. PDF, DOCX and XLSX documents are the sample ones; the other formats are written here.

    DOCKET_TEST_DOCKETD=... agent/python/.venv/bin/python scripts/qa/rust/default_paths.py [--keep DIR]
"""
import argparse, json, pathlib, shutil, sys, tempfile, time

import e2e  # the scratch daemon and stand-in model
from tests.isolation import development_docketd

SAMPLES = e2e.ROOT / "scripts/alpha/sample-docs"


def documents(base: pathlib.Path) -> dict[str, pathlib.Path]:
    folder = base / "files"
    folder.mkdir(exist_ok=True)
    written = {"txt": "The North region revenue was 1,100 pounds.\n", "md": "# Notes\n\nThe depot opens at nine.\n",
               "csv": "Company,Units\nAcme,120\n", "html": "<h1>Rota</h1><p>Monday is Asha.</p>\n",
               "eml": "From: a@example.test\nTo: b@example.test\nSubject: Rota\n\nMonday is Asha.\n"}
    out = {}
    for kind, text in written.items():
        out[kind] = folder / f"sample-{kind}.{kind}"
        out[kind].write_text(text)
    for path in SAMPLES.iterdir():
        kind = path.suffix.lstrip(".")
        if kind in ("pdf", "docx", "xlsx"):
            out[kind] = path
    return out


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", help="keep the scratch folder here")
    args = parser.parse_args()
    binary = development_docketd()
    if binary is None:
        print("no usable development build", file=sys.stderr)
        return 2
    base = pathlib.Path(args.keep or tempfile.mkdtemp(prefix="dk-default-paths-"))
    base.mkdir(parents=True, exist_ok=True)
    model = e2e.Planner()
    service = e2e.Service(base, binary, "python", model, pass_through=False)
    launches, worker = base / "launches.log", base / "worker.sh"
    worker.write_text(worker.read_text().replace("#!/bin/sh\n", f'#!/bin/sh\necho "$@" >> {launches}\n', 1))
    launches.write_text("")
    service.env.update(DOCKET_WORKER_LIFECYCLE="on_demand", DOCKET_QUERY_EXECUTION="rust",
                       DOCKET_QUERY_MODEL_ADDR=model.url.removeprefix("http://"), DOCKET_WORKER_IDLE_MS="1000")
    service.env.pop("DOCKET_RUST_EXECUTION")
    rows, seen = [], 0

    def row(operation: str, outcome: str):
        nonlocal seen
        started = launches.read_text().split("\n")[:-1]
        rows.append({"operation": operation, "python": started[seen:], "outcome": outcome})
        seen = len(started)

    def imported(path) -> str:
        code, body = service.daemon.request("POST", "/v1/imports", {"paths": [str(path)]})
        assert code in (200, 202), body
        done = service.until("the import did not finish", lambda: (
            state := service.daemon.request("GET", f"/v1/imports/{body['import_id']}")[1])["state"] in
            ("succeeded", "partial", "failed", "cancelled") and state, limit=240)
        return done["state"] + "".join(f" ({f.get('message')})" for f in done["files"] if f.get("status") != "indexed")[:120]

    def get(path) -> tuple[int, dict]:
        return service.daemon.request("GET", path)

    def screens(label: str):
        for path in ("/v1/documents", "/v1/sources"):
            code, body = get(path)
            row(f"{label}: {path}", f"{code}")
        for path in ("/v1/config", "/v1/models", "/v1/status"):
            code, body = get(path)
            row(f"{label}: {path}", f"{code}")

    try:
        with service:
            time.sleep(1)
            row("start on an empty library", "up")
            screens("empty")
            files = documents(base)
            for kind in ("txt", "md", "csv", "xlsx", "pptx", "docx", "pdf", "html", "eml"):
                if kind in files:
                    row(f"import {kind}", imported(files[kind]))
            # A second round: the library now exists, so only the format decides.
            for kind, text in (("txt", "The South region revenue was 2,300 pounds.\n"), ("md", "# Again\n\nSecond.\n")):
                again = base / "files" / f"second.{kind}"
                again.write_text(text)
                row(f"import a second {kind}", imported(again))
            screens("filled")
            task = service.daemon.ask("What was the North region revenue?")
            row("question", f"{task.state} abstained={(task.result or {}).get('abstained')}")
            cited = (task.result or {}).get("citations") or []
            if cited:
                body = service.daemon.evidence(task.id, cited[0]["chunk_id"])
                row("open a citation", str(body.get("outcome")))
            document = get("/v1/documents")[1]["documents"][0]["document_id"]
            code, body = service.daemon.request("POST", "/v1/documents/remove", {"document_id": document})
            row("remove a document", f"{code} {body.get('outcome')}")
        with service:
            time.sleep(1)
            row("restart over the library", "up")
    finally:
        model.close()
    for entry in rows:
        print(f"{entry['operation']:<32} {entry['outcome'][:60]:<62} {'PYTHON ' + '; '.join(entry['python']) if entry['python'] else 'rust'}")
    if args.keep:
        (base / "report.json").write_text(json.dumps(rows, indent=1))
    else:
        shutil.rmtree(base, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())
