#!/usr/bin/env python3
"""Local and remote model server settings, through a running `docketd` with native questions.

"Remote" is the stand-in listening on this machine's own non-loopback address: the daemon must treat it as remote, and no
traffic leaves the computer. No generation reaches a real model. Skips the remote cases when there is no such address.

    DOCKET_TEST_DOCKETD=... agent/python/.venv/bin/python scripts/qa/rust/inference_config.py
"""
import pathlib, shutil, socket, sys, tempfile, threading
from http.server import ThreadingHTTPServer

import e2e
import scripted_model
from tests.isolation import development_docketd

QUESTION = "What was the North region revenue?"
ALLOW, INSECURE = "DOCKET_ALLOW_REMOTE_INFERENCE", "DOCKET_ALLOW_INSECURE_REMOTE_INFERENCE"


def own_address():
    probe = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        probe.connect(("192.0.2.1", 9))  # documentation address; a UDP connect sends nothing
        address = probe.getsockname()[0]
    except OSError:
        return None
    finally:
        probe.close()
    return None if address.startswith("127.") else address


def standin(host):
    server = scripted_model.Server(upstream=None)
    handler = server.httpd.RequestHandlerClass
    server.close()
    server.httpd = ThreadingHTTPServer((host, 0), handler)
    server.url = f"http://{host}:{server.httpd.server_address[1]}"
    threading.Thread(target=server.httpd.serve_forever, daemon=True).start()
    return server


def ask(binary, query_server, settings):
    """Import with a loopback stand-in (Python, unchanged), then ask natively with `settings` naming the model server."""
    base = pathlib.Path(tempfile.mkdtemp(prefix="dk-inference-"))
    local = e2e.Planner()
    try:
        with e2e.Service(base, binary, "python", local, pass_through=False) as service:
            service.load()
        service = e2e.Service(base, binary, "python", local, pass_through=False)
        service.env.update(DOCKET_QUERY_EXECUTION="rust", DOCKET_WORKER_LIFECYCLE="on_demand", **settings)
        before = query_server.generations
        with service:
            task = service.daemon.ask(QUESTION)
        result = task.result or {}
        answered = task.state == "succeeded" and "1,100" in (result.get("answer") or "")
        why = next((e.get("message") for e in task.events if e.get("type") == "error"), "")
        return answered, query_server.generations - before, why
    finally:
        local.close()
        shutil.rmtree(base, ignore_errors=True)


def main() -> int:
    binary = development_docketd()
    if binary is None:
        print("no usable development build", file=sys.stderr)
        return 2
    cases = []
    local = standin("127.0.0.1")
    cases.append(("local, by DOCKET_INFERENCE_HOST", local, {"DOCKET_INFERENCE_HOST": local.url}, True))
    address = own_address()
    servers = [local]
    if address:
        remote = standin(address)
        servers.append(remote)
        host = {"DOCKET_INFERENCE_HOST": remote.url}
        cases += [("remote without opt-in", remote, host, False),
                  ("remote http, one opt-in", remote, {**host, ALLOW: "true"}, False),
                  ("remote http, both opt-ins", remote, {**host, ALLOW: "true", INSECURE: "true"}, True)]
    else:
        print("no non-loopback address: remote cases skipped")
    ok = True
    for name, server, settings, expected in cases:
        answered, generations, why = ask(binary, server, settings)
        good = answered == expected and (generations > 0) == expected
        ok &= good
        print(f"{'ok ' if good else 'BAD'} {name}: answered={answered} model_requests={generations} {why[:110]}")
    for server in servers:
        server.close()
    print("PASS" if ok else "FAIL")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
