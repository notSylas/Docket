"""Long-session soak against a RUNNING scratch alpha, using only requests that need no language model (inventory, calculator, conversation
commands, task submit/cancel). Reports gateway resident memory, open files and threads before and after, and request failures.
Usage: python tools/soak.py ALPHA_STATE_DIR GATEWAY_PID [--rounds N]"""
import argparse, http.client, json, os, socket, sys, threading, time

class U(http.client.HTTPConnection):
    def __init__(self, path): super().__init__("x"); self.p = path
    def connect(self): self.sock = socket.socket(socket.AF_UNIX); self.sock.settimeout(60); self.sock.connect(self.p)

def call(path, method, url, body=None, accept=None):
    c = U(path); h = {"Content-Type": "application/json"}
    if accept: h["Accept"] = accept
    c.request(method, url, json.dumps(body) if body is not None else None, h); r = c.getresponse(); d = r.read(); c.close(); return r.status, d

def proc(pid):
    rss = int([l for l in open(f"/proc/{pid}/status") if l.startswith("VmRSS")][0].split()[1]) // 1024
    return {"rss_mb": rss, "fds": len(os.listdir(f"/proc/{pid}/fd")), "threads": len(os.listdir(f"/proc/{pid}/task"))}

if __name__ == "__main__":
    ap = argparse.ArgumentParser(); ap.add_argument("state"); ap.add_argument("pid", type=int); ap.add_argument("--rounds", type=int, default=150)
    a = ap.parse_args(); g = os.path.join(a.state, "k.sock")
    before = proc(a.pid); fails = []; t0 = time.time(); ids = []
    def ok(label, st, want=(200, 202)):
        if st not in want: fails.append((label, st))
    for i in range(a.rounds):
        st, d = call(g, "POST", "/v1/kivon/conversations", {"action": "new"}); ok("new", st); cur = json.loads(d)["current"]; ids.append(cur)
        st, d = call(g, "POST", "/v1/ask", {"question": "What documents do I have?"}, "text/event-stream"); ok("inventory", st)
        st, d = call(g, "POST", "/v1/ask", {"question": "What is 12 times 7?"}, "text/event-stream"); ok("calc", st)
        st, d = call(g, "POST", "/v1/kivon/spoken", {"spoken": ["x"], "interrupted": i % 3 == 0}); ok("spoken", st)
        if i % 5 == 0:   # a task started and cancelled at once
            st, d = call(g, "POST", "/v1/tasks", {"kind": "ask", "question": "What is 3 plus 4?"}); ok("task", st)
            if st in (200, 202):
                tid = json.loads(d).get("id") or json.loads(d).get("task_id")
                if tid: call(g, "POST", f"/v1/tasks/{tid}/cancel", {})
        if len(ids) > 3:
            old = ids.pop(0); st, d = call(g, "POST", "/v1/kivon/conversations", {"action": "delete", "id": old}); ok("delete", st)
        if i % 10 == 0:
            st, d = call(g, "POST", "/v1/kivon/conversations", {"action": "switch", "id": ids[0]}); ok("switch", st)
    after = proc(a.pid)
    print(json.dumps({"rounds": a.rounds, "seconds": round(time.time() - t0, 1), "before": before, "after": after, "failures": fails[:10], "failure_count": len(fails),
                      "conversation_files": len([f for f in os.listdir(os.path.join(a.state, "conversations")) if f.endswith(".json")])}, indent=1))
