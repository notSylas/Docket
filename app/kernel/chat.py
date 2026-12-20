"""Terminal client for the experimental agent kernel. Standard library only; talks to the daemon's Unix socket.

    chat.py --socket PATH                  interactive: /new, /why, /quit; Ctrl-C cancels the question in progress
    chat.py --socket PATH "q1" "q2" ...    one conversation, then exit
    chat.py --socket PATH --json "q" ...   the same, one JSON reply per line
"""
import argparse, http.client, json, os, pathlib, socket, sys, threading, time, uuid


class Conn(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("docket", timeout=600)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def call(path, method, url, body=None):
    c = Conn(path)
    try:
        c.request(method, url, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"} if body is not None else {})
        r = c.getresponse()
        return r.status, json.loads(r.read() or b"null")
    finally:
        c.close()


def turn(sock, conv, text):
    """Ctrl-C while waiting cancels this turn's work and still reports what the runtime says happened."""
    request, out = uuid.uuid4().hex, {}
    body = {"utterance": text, "conversation_id": conv, "request_id": request}
    t = threading.Thread(target=lambda: out.update(zip(("status", "reply"), call(sock, "POST", "/v1/kernel/turns", body))), daemon=True)
    t.start()
    while t.is_alive():
        try:
            t.join(0.2)
        except KeyboardInterrupt:
            call(sock, "POST", "/v1/kernel/cancel", {"scope": "task", "request_id": request})
    if out.get("status") != 200:
        return {"error": out.get("reply")}
    return out["reply"]


def show(reply):
    if "error" in reply:
        return print("error:", reply["error"])
    t = reply["turn"]
    print(t["answer"] or f"({t['status']})")
    tool = (t.get("action") or {}).get("tool", "-")
    source = {"model": "worded by the model, not checked against your documents", "documents": "from your documents", "computed": "calculated",
              "library": "from the library", "email": "from your mail"}.get(t["grounding"], "no result")
    print(f"  [{t['status']} | {t['path']} | tool {tool} | {source} | {reply.get('elapsed_ms', 0) / 1000:.1f}s, {reply.get('model_calls', 0)} planner/reply calls]")
    for c in t.get("citations", []):
        print(f"  source: {c['source_display_name']}")
    for n in t.get("notes", []):
        print(f"  note: {n}")


def import_folder(sock, folders):
    """Import whatever in these folders the library does not already hold by name."""
    deadline = time.time() + 120
    while time.time() < deadline:                                  # the worker may still be starting
        status, reply = call(sock, "GET", "/v1/documents")
        if status == 200:
            break
        time.sleep(0.5)
    else:
        return False
    held = {d["name"] for d in reply["documents"]}
    paths = sorted(str(p.resolve()) for folder in folders for p in pathlib.Path(folder).iterdir() if p.is_file() and p.name not in held)
    if not paths:
        return True
    status, reply = call(sock, "POST", "/v1/imports", {"paths": paths})
    if status >= 300:
        print(reply, file=sys.stderr)
        return False
    deadline = time.time() + 600
    while time.time() < deadline:
        state = call(sock, "GET", f"/v1/imports/{reply['import_id']}")[1].get("state")
        if state in ("succeeded", "partial", "failed", "cancelled"):
            print(f"import {state}; documents: {call(sock, 'GET', '/v1/documents')[1].get('total')}", file=sys.stderr)
            return state == "succeeded"
        time.sleep(0.5)
    return False


def main():
    p = argparse.ArgumentParser()
    p.add_argument("--socket", required=True)
    p.add_argument("--status", action="store_true")
    p.add_argument("--import", dest="folder", nargs="+")
    p.add_argument("--json", action="store_true")
    p.add_argument("questions", nargs="*")
    a = p.parse_args()
    if a.folder:
        sys.exit(0 if import_folder(a.socket, a.folder) else 1)
    if a.status:
        return print("capabilities:", ", ".join(call(a.socket, "GET", "/v1/status")[1]["capabilities"]))
    conv = uuid.uuid4().hex
    if a.questions:
        for q in a.questions:
            reply = turn(a.socket, conv, q)
            if a.json:
                print(json.dumps(reply, ensure_ascii=False))
            else:
                print(f"\n> {q}")
                show(reply)
        return
    last = None
    print("Experimental read-only kernel. /new conversation, /why last turn, /quit.")
    while True:
        try:
            q = input("\n> ").strip()
        except (EOFError, KeyboardInterrupt):
            return print()
        if q == "/quit":
            return
        if q == "/new":
            conv, last = uuid.uuid4().hex, None
        elif q == "/why":
            print(json.dumps(last, indent=2, ensure_ascii=False))
        elif q:
            reply = turn(a.socket, conv, q)
            last = reply.get("turn", reply)
            show(reply)


if __name__ == "__main__":
    main()
