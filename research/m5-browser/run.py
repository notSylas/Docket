"""Send a script of utterances to a running kernel and keep every reply. Usage: run.py SOCKET OUT.jsonl script.json"""
import http.client, json, socket, sys, time

class Unix(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=200)
        self.path = path
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.connect(self.path)

def call(sock, method, path, body=None):
    c = Unix(sock)
    c.request(method, path, json.dumps(body) if body else None, {"Content-Type": "application/json"} if body else {})
    return json.loads(c.getresponse().read())

sock, out, script = sys.argv[1:4]
with open(out, "a") as f:
    for conv, said in json.load(open(script)):
        t = time.time()
        r = call(sock, "POST", "/v1/kernel/turns", {"conversation_id": conv, "utterance": said})
        turn = r["turn"]
        page = call(sock, "GET", "/v1/kernel/web").get("page") or {}
        f.write(json.dumps({"said": said, "wall_ms": round((time.time() - t) * 1000), "model_calls": r["model_calls"], "status": turn["status"],
                            "path": turn["path"], "tool": (turn.get("action") or {}).get("tool"), "answer": turn["answer"], "notes": turn["notes"],
                            "url": page.get("url"), "observe_ms": page.get("observe_ms"), "proposal": turn.get("proposal")}) + "\n")
        print(f'[{r["model_calls"]} gen {r["elapsed_ms"]} ms {turn["status"]} {(turn.get("action") or {}).get("tool")}] {said}\n   ' + turn["answer"][:260].replace("\n", " | "))
