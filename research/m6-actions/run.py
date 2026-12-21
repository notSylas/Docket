"""Send requests to a running kernel and record, for each, the reply and every action as the service then holds it.
Lines starting "!" press the approval control instead of saying anything: !approve, !reject.
    python3 run.py SOCKET SCRIPT.json OUT.jsonl"""
import http.client, json, socket, sys, time


class Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=300)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.connect(self.path)


def call(method, url, body=None):
    c = Unix(sys.argv[1])
    c.request(method, url, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"})
    r = c.getresponse()
    return r.status, json.loads(r.read() or b"null")


with open(sys.argv[3], "w") as out:
    for conv, said in json.load(open(sys.argv[2])):
        start = time.time()
        if said.startswith("!"):
            waiting = [a for a in call("GET", "/v1/kernel/actions")[1]["actions"] if a["state"] == "awaiting_approval"]
            if not waiting:
                row = {"said": said, "result": "nothing waiting"}
            else:
                a = waiting[-1]
                code, v = call("POST", f"/v1/kernel/actions/{a['id']}/{said[1:]}", {"digest": a["digest"]} if said == "!approve" else None)
                row = {"said": said, "http": code, "state": v.get("state"), "report": v.get("report")}
        else:
            code, v = call("POST", "/v1/kernel/turns", {"conversation_id": conv, "utterance": said})
            t = v.get("turn", {})
            row = {"said": said, "status": t.get("status"), "path": t.get("path"), "tool": (t.get("action") or {}).get("tool"), "proposal": t.get("proposal"),
                   "answer": t.get("answer"), "model_calls": v.get("model_calls"),
                   "waiting": [dict(a["preview"]) | {"tool": a["target"]} for a in call("GET", "/v1/kernel/actions")[1]["actions"] if a["state"] == "awaiting_approval"]}
        row["wall_ms"] = round((time.time() - start) * 1000)
        out.write(json.dumps(row) + "\n")
        out.flush()
        print(f"{said!r}\n    {row.get('status') or row.get('state')} {row.get('tool') or ''} calls={row.get('model_calls')} {str(row.get('answer') or row.get('report') or row.get('result'))[:230]!r}")
