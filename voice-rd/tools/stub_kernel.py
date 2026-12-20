"""A stand-in for the docketd agent kernel for audio tests: a long answer, a slow one when asked, and a log of what
arrived. No model runs.  python tools/stub_kernel.py SOCKET LOG.jsonl"""
import http.server, json, socketserver, sys, threading, time

ANSWER = ("The bakery opens at six thirty. The first delivery of flour arrives before seven, and the morning team checks it "
          "against the order sheet. Ovens are cleaned at the end of every shift. Unsold bread is given to the community "
          "kitchen on the same street. The rota for the following week is pinned by the back door every Thursday afternoon.")
PROPOSAL = ("I've prepared this. Nothing has been changed yet.\nOperation: Send this reply (simulated: no mail leaves this computer)\n"
            "Application: Simulated mail\nAccount: work\nThread: Deployment window\nTo: dana@northwind.example\nSubject: Re: Deployment window\n"
            "Message:\nHi Dana, could you send the updated test results before the deployment window? Thanks.\n"
            "Effect: A message is added to the simulated sent list. It cannot be taken back.\nIt is waiting for your approval in the desktop Actions panel.")
FULL = PROPOSAL.split("\n", 1)[1]
FILE_PROPOSAL = ("I've prepared this. Nothing has been changed yet.\nOperation: Create a new text file\nWorkspace: ws-1 (synthetic scratch files)\n"
                 "File: notes/summary.md\nCurrent version: does not exist yet\nMessage:\n" + ANSWER + "\n"
                 "Effect: A new file is written. Nothing existing is changed.\nIt is waiting for your approval in the desktop Actions panel.")
cancelled, n = set(), [0]


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def address_string(self):
        return "stub"

    def note(self, **rec):
        with open(sys.argv[2], "a") as f:
            f.write(json.dumps({"t": time.time(), **rec}) + "\n")

    def send_json(self, v):
        body = json.dumps(v).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        if self.path.startswith("/v1/kernel/tools"):
            return self.send_json({"tools": []})
        self.send_json({"documents": [{"name": "Bakery-Handbook.pdf"}], "sources": []})

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or "{}")
        if self.path.startswith("/v1/kernel/cancel"):
            self.note(kind="cancel", body=body)
            cancelled.add(body.get("request_id"))
            return self.send_json({"matched": 1})
        if not self.path.startswith("/v1/kernel/turns"):
            return self.send_json({})
        self.note(kind="turn", body=body)
        said, rid = body["utterance"].lower(), body["request_id"]
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        n[0] += 1
        status = "answered"
        if "slow" in said or "slowly" in said:
            for _ in range(80):
                if rid in cancelled:
                    status = "cancelled"
                    break
                time.sleep(0.1)
        turn = {"id": f"t{n[0]}", "status": status, "answer": FULL if "full preview" in said else PROPOSAL if "send it" in said else FILE_PROPOSAL if "write the file" in said else ANSWER, "citations": [], "grounding": "model"}
        try:
            self.wfile.write(f"event: result\ndata: {json.dumps({'conversation_id': 'c1', 'turn': turn})}\n\n".encode())
        except OSError:
            self.note(kind="client_gone", request_id=rid)


class S(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
    daemon_threads = True


if __name__ == "__main__":
    S(sys.argv[1], H).serve_forever()
