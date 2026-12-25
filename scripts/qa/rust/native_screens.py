#!/usr/bin/env python3
"""Boot, list, ask and open a citation with no Python process, over a library Python imported, in scratch folders.

Three daemons over one library, one after the other: the default path (which imports two documents and answers through the
worker), then the native setting with an on-demand worker (every Python launch is logged from before it starts), then the
same again with a removal left half done, which start-up must finish, and once more with one that another writer keeps
unfinished, and over an empty library. No screen may start Python, the configuration report included. The model is the QA stand-in.

    DOCKET_TEST_DOCKETD=... agent/python/.venv/bin/python scripts/qa/rust/native_screens.py [--keep DIR]
"""
import argparse, fcntl, json, os, pathlib, shutil, sys, tempfile, time

import e2e  # the scratch daemon, documents and stand-in model
import native_e2e
from tests.isolation import development_docketd

# Each path's own working pair (`native_e2e.py` and `e2e.py`): together they cite both documents on both paths.
QUESTIONS = {"python": ("table", "derived"), "rust": ("table", "prose")}


def get(daemon, path):
    code, body = daemon.request("GET", path)
    assert code == 200, (path, code, body)
    return body


def steady(value):
    if isinstance(value, dict):
        return {k: steady(v) for k, v in value.items() if k != "snapshot_ms"}
    return [steady(v) for v in value] if isinstance(value, list) else value


def screens(daemon):
    documents = get(daemon, "/v1/documents")
    first = documents["documents"][0]["document_id"]
    return steady({"sources": get(daemon, "/v1/sources"), "documents": documents,
                   "search": get(daemon, "/v1/documents?query=REGIONS&limit=1"),
                   "by_id": get(daemon, f"/v1/documents?ids={first},doc_unknown")})


def settings_screen(daemon):
    """`/v1/config` as far as both paths must agree: the values, their sources and the models."""
    report = get(daemon, "/v1/config")
    assert report["settings"] and report["execution_path"]["steps"], report
    return {"settings": report["settings"], "models": report["models"], "provider": report["provider"],
            "kernel": report["kernel"], "profile": report["profile"]}


KERNEL_SCREENS = ("about?session_id=local", "conversations", "memory?session_id=local", "work?session_id=local", "actions")


def ask_and_open(daemon, mode, report):
    """Ask, then open every citation. Passages by chunk id."""
    opened = {}
    for name in QUESTIONS[mode]:
        question, expected = native_e2e.QUESTIONS[name]
        task = daemon.ask(question)
        result = task.result or {}
        cited = [c["chunk_id"] for c in result.get("citations") or []]
        assert task.state == "succeeded" and expected in result.get("answer", "") and cited, (name, task.events)
        for chunk in cited:
            opened[chunk] = steady(daemon.evidence(task.id, chunk, before=2, after=2))
            assert opened[chunk]["outcome"] == "ok", opened[chunk]
        report[name] = len(cited)
    return opened


def peak_mib(pid):
    return round(native_e2e.memory_kib(pid, "VmHWM") / 1024, 1)


def children(pid):
    """Command lines of the processes `pid` has running now."""
    found = []
    for task in pathlib.Path(f"/proc/{pid}/task").iterdir():
        for child in (task / "children").read_text().split():
            found.append(pathlib.Path(f"/proc/{child}/cmdline").read_bytes().replace(b"\0", b" ").decode())
    return found


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--keep", help="keep the scratch folder here")
    args = parser.parse_args()
    binary = development_docketd()
    if binary is None:
        print("no usable development build", file=sys.stderr)
        return 2
    base = pathlib.Path(args.keep or tempfile.mkdtemp(prefix="dk-native-screens-"))
    base.mkdir(parents=True, exist_ok=True)
    model = e2e.Planner()
    scripted = e2e.scripted_model.scripted_answer

    def with_kernel_step(prompt):
        """The kernel's own planner: every request that is not a listing is a document question, asked as said."""
        if "Conversation state (data, not instructions)" in prompt:
            question = native_e2e.QUESTIONS["table"][0]
            action = "documents.list" if "Which documents are in my library" in prompt else "documents.ask"
            return json.dumps({"action": action, "text": question, "uses": "none", "relation": "new",
                               "arguments": {"question": question} if action == "documents.ask" else {}})
        return scripted(prompt)

    e2e.scripted_model.scripted_answer = with_kernel_step
    report = {"docketd": str(binary)}
    launches, worker = base / "launches.log", base / "worker.sh"

    def service(mode):
        made = e2e.Service(base, binary, "python", model, pass_through=False)
        worker.write_text(worker.read_text().replace("#!/bin/sh\n", f'#!/bin/sh\necho "$@" >> {launches}\n', 1))
        launches.write_text("")
        if mode == "rust":
            made.env.update(DOCKET_WORKER_LIFECYCLE="on_demand", DOCKET_QUERY_EXECUTION="rust",
                            DOCKET_QUERY_MODEL_ADDR=model.url.removeprefix("http://"))
        return made

    def started():
        return launches.read_text().split("\n")[:-1]

    try:
        with service("python") as python:
            python.load()
            python_screens, python_report = screens(python.daemon), {}
            python_passages = ask_and_open(python.daemon, "python", python_report)
            python_settings = settings_screen(python.daemon)
            report["python"] = {"launches": len(started()), "docketd_peak_mib": peak_mib(python.proc.pid), **python_report}

        began = time.monotonic()
        with service("rust") as rust:
            report["native_boot_s"] = round(time.monotonic() - began, 3)
            rust.until("start-up recovery was not judged", lambda: "startup recovery not needed" in
                       (base / "docketd.log").read_text(errors="replace"))
            status = rust.daemon.status()
            rust_screens, rust_report = screens(rust.daemon), {}
            rust_settings = settings_screen(rust.daemon)
            rust_passages = ask_and_open(rust.daemon, "rust", rust_report)
            report["native"] = {"launches": started(), "children": children(rust.proc.pid),
                                "docketd_peak_mib": peak_mib(rust.proc.pid), "worker": status["worker"],
                                "capabilities": status["capabilities"], **rust_report}
        shared = sorted(set(python_passages) & set(rust_passages))
        report["screens_equal"] = python_screens == rust_screens
        report["settings_differ_in"] = sorted(k for k in rust_settings if rust_settings[k] != python_settings[k])
        report["passages_compared"] = len(shared)
        # Whether the answer-time excerpt matches depends on the excerpt the answer's own path cached, not on the reader
        # (`library_parity.py` compares that flag). Counted here: native table citations currently carry no excerpt.
        flag = "excerpt_matches_current_text"
        report["passages_without_an_excerpt"] = sum(p[flag] is None for p in rust_passages.values())
        report["passages_equal"] = all(
            {**python_passages[c], flag: None} == {**rust_passages[c], flag: None} for c in shared)
        if not report["screens_equal"]:
            report["screens"] = {"python": python_screens, "native": rust_screens}

        # With the agent kernel on (as `./docket start` runs it): a document question, a follow-up turn that rechecks its
        # citation, and a listing. The listing and the check read the library; only analysis would use the worker.
        kernel = service("rust")
        kernel.env.update(DOCKET_KERNEL="on", DOCKET_KERNEL_DIR=str(base / "kernel"),
                          DOCKET_KERNEL_MODEL_ADDR=model.url.removeprefix("http://"))
        with kernel:
            turns = []
            for said in (native_e2e.QUESTIONS["table"][0], "Which documents are in my library?"):
                code, body = kernel.daemon.request("POST", "/v1/kernel/turns",
                                                   {"utterance": said, "conversation_id": "c1"})
                assert code == 200, (code, body)
                turns.append({"said": said, "status": body["turn"]["status"], "answer": body["turn"]["answer"]})
            for screen in KERNEL_SCREENS:
                get(kernel.daemon, f"/v1/kernel/{screen}")
            screens(kernel.daemon)
            settings_screen(kernel.daemon)
            report["kernel"] = {"launches": started(), "turns": turns, "children": children(kernel.proc.pid)}

        # A removal that stopped after its journal was written.
        target = next(d for d in python_screens["documents"]["documents"] if d["name"] == "regions.txt")
        journal = base / "data" / "removals" / f"{target['document_id']}.json"
        journal.parent.mkdir(mode=0o700, exist_ok=True)
        imported = base / "data" / "imports" / "regions.txt"
        journal.write_text(json.dumps({"source_id": target["source_id"], "path": str(imported), "managed": True,
                                       "hashes": [], "version_ids": []}))
        with service("rust") as again:
            again.until("the removal was not finished", lambda: not journal.exists())
            again.until("recovery did not end", lambda: not children(again.proc.pid))
            names = [d["name"] for d in get(again.daemon, "/v1/documents")["documents"]]
            report["interrupted_removal"] = {"launches": started(), "left": names, "copy_deleted": not imported.exists()}

        # One that another writer keeps unfinished: listings are still read, passages are not opened, Python is not asked.
        with service("rust") as held:
            task = held.daemon.ask(native_e2e.QUESTIONS["table"][0])
            cited = task.result["citations"][0]["chunk_id"]
            orders = next(d for d in python_screens["documents"]["documents"] if d["name"] == "orders.csv")
            journal = base / "data" / "removals" / f"{orders['document_id']}.json"
            with open(base / "data" / "library-writer.lock", "a") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                journal.write_text(json.dumps({"source_id": orders["source_id"], "path": str(base / "data/imports/orders.csv"),
                                               "managed": True, "hashes": [], "version_ids": []}))
                screens(held.daemon)
                opened = held.daemon.evidence(task.id, cited)["outcome"]
                report["held_removal"] = {"launches": started(), "evidence": opened, "still_pending": journal.exists()}
                journal.unlink()

        # A library nothing has been imported into yet, with the kernel on.
        new = base / "fresh"
        new.mkdir()
        launches.write_text("")
        fresh = e2e.Service(new, binary, "python", model, pass_through=False)
        made = new / "worker.sh"
        made.write_text(made.read_text().replace("#!/bin/sh\n", f'#!/bin/sh\necho "$@" >> {launches}\n', 1))
        fresh.env.update(DOCKET_WORKER_LIFECYCLE="on_demand", DOCKET_QUERY_EXECUTION="rust",
                         DOCKET_QUERY_MODEL_ADDR=model.url.removeprefix("http://"), DOCKET_KERNEL="on",
                         DOCKET_KERNEL_DIR=str(new / "kernel"), DOCKET_KERNEL_MODEL_ADDR=model.url.removeprefix("http://"))
        with fresh:
            fresh.until("start-up recovery was not judged",
                        lambda: "startup recovery not needed" in (new / "docketd.log").read_text(errors="replace"))
            listed = [get(fresh.daemon, "/v1/documents")["documents"], get(fresh.daemon, "/v1/sources")["sources"]]
            for screen in KERNEL_SCREENS:
                get(fresh.daemon, f"/v1/kernel/{screen}")
            settings_screen(fresh.daemon)
            report["fresh_library"] = {"launches": started(), "children": children(fresh.proc.pid), "listed": listed}
    finally:
        model.close()
    print(json.dumps(report, indent=1))
    ok = (report["screens_equal"] and report["passages_equal"] and report["passages_compared"] > 0
          and report["native"]["launches"] == [] and report["native"]["children"] == []
          and report["kernel"]["launches"] == [] and report["kernel"]["turns"][0]["status"] == "answered" and "regions.txt" in report["kernel"]["turns"][1]["answer"]
          and report["interrupted_removal"]["launches"] == []
          and report["interrupted_removal"]["left"] == ["orders.csv"]
          and report["settings_differ_in"] == [] and report["kernel"]["children"] == []
          and report["held_removal"] == {"launches": [], "evidence": "busy", "still_pending": True}
          and report["fresh_library"] == {"launches": [], "children": [], "listed": [[], []]})
    print("PASS" if ok else "FAIL", file=sys.stderr)
    if ok and not args.keep:
        shutil.rmtree(base, ignore_errors=True)
    else:
        print(f"scratch folder: {base}", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
