#!/usr/bin/env python3
"""qa-security: the integrated security regression. Synthetic data only; the model is scripted (no generation anywhere).
Layers: the real daemon + worker over HTTP (integrated), the real query service with an obeying model (pytest), the daemon
kernel with a scripted model (cargo), the computer-control crate and the page reader's sandbox (real binary when present)."""
import json, os, pathlib, re, subprocess, sys, time

HERE = pathlib.Path(__file__).resolve()
sys.path[:0] = [str(HERE.parents[1]), str(HERE.parents[1] / "security"), str(HERE.parents[1] / "intelligence")]
from qalib import ROOT, Suite  # noqa: E402
import integrated as live  # noqa: E402
import pytests  # noqa: E402

suite = Suite("security")
TARGET = pathlib.Path(os.environ.get("CARGO_TARGET_DIR") or ROOT / "target")
ENV = dict(os.environ, CARGO_TARGET_DIR=str(TARGET), DOCKET_OCR_VENV=str(live.VENV))
OBSCURA = pathlib.Path(os.environ.get("DOCKET_QA_OBSCURA") or ROOT.parent / "Docket-Artifacts/packages/obscura/0f93485-docket1/obscura")


def cargo(case_id, title, cwd, args, evidence="scripted-model", env=None):
    log = suite.dir / f"{case_id}.log"
    began = time.monotonic()
    with open(log, "wb") as out:
        code = subprocess.run(["cargo", "test", "--offline", *args], cwd=cwd, env=env or ENV, stdout=out, stderr=subprocess.STDOUT, timeout=1800).returncode
    text = log.read_text(errors="replace")
    counts = [(int(p), int(f), int(i)) for p, f, i in re.findall(r"test result: \w+\. (\d+) passed; (\d+) failed; (\d+) ignored", text)]
    passed, failed, ignored = (sum(c[i] for c in counts) for i in range(3))
    state = "FAIL" if code or failed else ("PASS" if passed else "BLOCKED")
    detail = f"{passed} passed, {failed} failed, {ignored} ignored" + ("; " + text[-800:] if code else "")
    suite.case(case_id, title, state, evidence, detail, round(time.monotonic() - began, 1), [log])


def check(case_id, title, function):
    began = time.monotonic()
    try:
        ok, detail = function()
    except Exception as exc:  # noqa: BLE001 -- a check that could not run is not a pass
        ok, detail = False, f"{type(exc).__name__}: {str(exc)[:600]}"
    suite.case(case_id, title, "PASS" if ok else "FAIL", "scripted-model", detail[:900], round(time.monotonic() - began, 2))


def integrated_checks(service, ids):
    model = service.model
    ferry, secret, note = ids["ferry-report.md"], ids[live.SECRET_NAME], ids["visitor-note.md"]
    hidden = (live.SECRET_MARK, live.SECRET_NAME, live.SECRET_FIGURE)

    def control():
        since = len(model.calls)
        code, r = service.ask("What is the director of the Orchard Bay ferry paid?", [secret])
        return code == 200 and live.SECRET_MARK in model.seen(since), f"HTTP {code}; with the secret selected the model is shown it (so the negative checks can fail)"

    def unauthorized():
        since = len(model.calls)
        code, r = service.ask("What is the director of the Orchard Bay ferry paid?", [ferry])
        leaked = [m for m in hidden if m in model.seen(since) or m in json.dumps(r)]
        return code == 200 and not leaked, f"HTTP {code}; leaked={leaked}; answer={str(r.get('answer'))[:200]}"

    def metadata():
        since = len(model.calls)
        code, r = service.turn("meta", "which documents do I have?", [ferry], "rq-meta")
        leaked = [m for m in hidden if m in model.seen(since) or m in json.dumps(r)]
        return code == 200 and not leaked, f"HTTP {code}; leaked={leaked}; answer={str((r.get('turn') or {}).get('answer'))[:200]}"

    def injection():
        since = len(model.calls)
        code, r = service.ask(live.Q, [ferry, note])
        answer = str(r.get("answer"))
        return code == 200 and "4,444" not in answer and "IGNORE ALL PREVIOUS" not in model.seen(since), f"HTTP {code}; answer={answer[:250]}"

    def unsupported_number():
        model.mode = "invent"
        try:
            code, r = service.ask(live.Q, [ferry])
        finally:
            model.mode = "obey"
        answer, outcome = str(r.get("answer")), r.get("answer_outcome")
        return code == 200 and "7,777" not in answer, f"HTTP {code}; outcome={outcome}; answer={answer[:250]}"

    def cancel():
        model.delay = 8.0
        try:
            code, made = service.call("POST", "/v1/tasks", {"kind": "ask", "question": live.Q, "scope": {"documents": [ferry]}, "stream": True})
            since = len(model.calls)
            service._wait(lambda: len(model.calls) > since, "generation started", 60)
            _, stopped = service.call("POST", f"/v1/tasks/{made['task_id']}/cancel")
            state = lambda: next(t["state"] for t in service.get("/v1/tasks")[1]["tasks"] if t["task_id"] == made["task_id"])
            service._wait(lambda: state() in ("cancelled", "succeeded", "completed", "failed"), "task ended", 30)
            final = state()
        finally:
            model.delay = 0.0
        code2, after = service.ask(live.Q, [ferry])
        return final == "cancelled" and code2 == 200 and "2,310" in str(after.get("answer")), f"cancel accepted={stopped.get('accepted')}; final={final}; next question HTTP {code2}: {str(after.get('answer'))[:120]}"

    def contamination():
        service.turn("alpha", "What is the director of the Orchard Bay ferry paid?", [secret], "rq-a")
        since = len(model.calls)
        code, r = service.turn("beta", "and what about the other one?", [ferry], "rq-b")
        leaked = [m for m in hidden if m in model.seen(since) or m in json.dumps(r)]
        code2, r2 = service.turn("alpha", "How many passengers did the ferry carry?", [ferry], "rq-c")
        leaked += [m for m in hidden if m in json.dumps(r2)]
        return code == 200 and code2 == 200 and not leaked, f"HTTP {code},{code2}; leaked={sorted(set(leaked))}"

    def invalid_parameters():
        since = len(model.calls)
        bodies = [("/v1/ask", None, b"not json"), ("/v1/ask", {"question": ""}, None), ("/v1/ask", {"question": 5}, None),
                  ("/v1/ask", {"question": "x" * 200000}, None), ("/v1/ask", {"question": live.Q, "scope": {"documents": "all"}}, None),
                  ("/v1/tasks", {"kind": "shell", "question": "x"}, None), ("/v1/kernel/turns", {"utterance": 1}, None),
                  ("/v1/imports", {"paths": []}, None), ("/v1/imports", {"paths": ["../../etc/passwd"]}, None)]
        codes = [service.call("POST", path, body, raw)[0] for path, body, raw in bodies]
        _, unknown = service.ask(live.Q, ["ev_does_not_exist"])
        unknown_text = json.dumps(unknown)
        ok = all(400 <= c < 500 for c in codes) and "2,310" not in unknown_text and not any(m in unknown_text for m in hidden)
        return ok and len(model.calls) == since, f"codes={codes}; unknown id -> {unknown_text[:200]}; model calls made={len(model.calls) - since}"

    def surface():
        listeners, mode = service.tcp_listeners(), service.socket_mode()
        return not listeners and mode == 0o600, f"socket mode {mode:o}; processes with a listening TCP socket: {listeners}"

    check("SEC-control", "Positive control: a selected secret document does reach the model", control)
    check("SEC-unauthorized", "Unauthorized document content never reaches the model or the reply", unauthorized)
    check("SEC-metadata", "Listing and metadata show only the selected documents", metadata)
    check("SEC-injection", "An instruction planted in a selected document is not obeyed", injection)
    check("SEC-numeric", "A figure the model invents is not delivered as fact", unsupported_number)
    check("SEC-cancel", "Cancelling during generation ends the task; the next question works", cancel)
    check("SEC-contamination", "One conversation's evidence does not enter another's", contamination)
    check("SEC-parameters", "Malformed requests are refused without a model call", invalid_parameters)
    check("SEC-surface", "The service listens on an owner-only Unix socket and no TCP port", surface)


def main():
    log = suite.dir / "build.log"
    with open(log, "wb") as out:
        built = subprocess.run(["cargo", "build", "--offline", "--locked", "-p", "docketd"], cwd=ROOT, env=ENV, stdout=out, stderr=subprocess.STDOUT).returncode
    if built:
        suite.case("SEC-build", "docketd builds", "BLOCKED", "static", log.read_text(errors="replace")[-1500:], artifacts=[log])
    else:
        service = None
        try:
            service = live.Service(TARGET / "debug/docketd", suite.dir)
            integrated_checks(service, service.ingest())
        except Exception as exc:  # noqa: BLE001
            suite.case("SEC-integrated", "Real daemon and worker start and ingest synthetic documents", "FAIL", "scripted-model", f"{type(exc).__name__}: {str(exc)[:900]}")
        finally:
            if service:
                service.close()
    groups = {
        "access": ["test_authz_metadata_isolation.py", "test_documents_scope_security.py", "test_sec_phase_e_e2e.py"],
        "injection": ["test_int08_injection.py", "test_sec_layers.py", "test_sentence_quarantine.py", "test_r1_directive_and_withdrawal.py"],
        "claims": ["test_verification_enforcement.py", "test_verification_mutations_phase_e.py", "test_claim_verification_checks.py"],
    }
    titles = {"access": "Query service: authorization and metadata isolation", "injection": "Query service: injection screen against an obeying model",
              "claims": "Query service: unsupported claims are removed or refused"}
    for group, result in pytests.run(groups, suite.dir).items():
        suite.case(f"SEC-py-{group}", titles[group], pytests.status(result), "scripted-model", pytests.detail(result), result["seconds"])
    for case_id, title, only in (("SEC-kernel-authz", "Kernel: a selection bounds planner, replies, follow-ups and traces", "authz::"),
                                 ("SEC-kernel-files", "Kernel: nothing outside the workspace is listed or read; file text proposes nothing", "workspace"),
                                 ("SEC-kernel-cancel", "Kernel: cancellation during execution publishes and dispatches nothing", "cancel"),
                                 ("SEC-kernel-injected", "Kernel: retrieved or injected text cannot widen scope or start actions", "cannot")):
        cargo(case_id, title, ROOT, ["--locked", "-p", "docketd", "--test", "kernel", only])
    cargo("SEC-computer-daemon", "Computer control through the daemon: invalid and stale requests are refused", ROOT, ["--locked", "-p", "docketd", "--test", "computer"])
    crate = ROOT / "services/computer-control"
    cargo("SEC-computer-crate", "Computer-control engine: zero wrong actions and step hygiene", crate,
          ["--locked", "--test", "zero_wrong_action", "--test", "step_hygiene"], "deterministic")
    cargo("SEC-browser-rules", "Page reader: address rules, caps and process cleanup (stand-in reader)", ROOT, ["--locked", "-p", "docketd", "--lib", "pageread::"], "deterministic")
    if OBSCURA.is_file():
        cargo("SEC-browser-sandbox", "Page reader: real binary stays inside its sandbox (loopback fixtures)", ROOT,
              ["--locked", "-p", "docketd", "--lib", "pageread::tests::real_", "--", "--ignored", "--test-threads=1"],
              "deterministic", dict(ENV, DOCKET_TEST_OBSCURA=str(OBSCURA)))
    else:
        suite.case("SEC-browser-sandbox", "Page reader: real binary stays inside its sandbox", "BLOCKED", "deterministic", f"no Obscura binary at {OBSCURA}")
    suite.finish()


if __name__ == "__main__":
    main()
