"""The real gateway with the language model blocked and the daemon replaced by a stub that always gives the same long answer:
something for the voice runtime to speak when testing turn-taking and interruption. No generation can happen.

  python tools/stub_gateway.py SOCKET        then: docket-voice-rd talk ... --socket SOCKET
"""
import json, pathlib, sys, tempfile, threading

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))
import replay_session as replay
from kivon import gateway, intent
from kivon.conversations import Store

ANSWER = ("The bakery opens at six thirty. The first delivery of flour arrives before seven, and the morning team checks it against "
          "the order sheet. Ovens are cleaned at the end of every shift. Unsold bread is given to the community kitchen on the "
          "same street. The rota for the following week is pinned by the back door every Thursday afternoon.")


class Daemon(replay.Daemon):
    def do_GET(self):
        if self.path.startswith("/v1/sources"):
            return self._send({"sources": []})
        super().do_GET()

    def do_POST(self):
        if "text/event-stream" not in (self.headers.get("Accept") or ""):
            return super().do_POST()
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        out = {"answer": ANSWER, "abstained": False, "citations": [], "warnings": []}
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.end_headers()
        self.wfile.write(f"event: result\ndata: {json.dumps(out)}\n\n".encode())


def main():
    tmp = pathlib.Path(tempfile.mkdtemp())

    class U(replay.socketserver.ThreadingMixIn, replay.socketserver.UnixStreamServer):
        daemon_threads = True

    daemon = U(str(tmp / "d.sock"), Daemon)
    daemon.library, daemon.asked = ["Bakery-Handbook.pdf"], []
    daemon.reply = lambda req: {"answer": ANSWER, "abstained": False, "citations": []}
    threading.Thread(target=daemon.serve_forever, daemon=True).start()

    def understood(messages, schema=None, cancel=None, num_predict=600):
        said = json.loads(messages[-1]["content"])["current_turn"]
        return json.dumps({"capability": "documents", "turn_type": "new", "operation": "", "location": "", "date_expression": "",
                           "period": "", "negations": [], "unresolved": [], "public_search_query": said})

    intent.understand.__defaults__ = intent.understand.__defaults__[:-1] + (understood,)
    gateway.llm = lambda *a, **k: "All right."
    assistant = gateway.Assistant(str(tmp / "d.sock"), "private", store=Store(tmp / "conv"))
    gateway.Server(pathlib.Path(sys.argv[1]), assistant, tmp / "routes.jsonl").serve_forever()


if __name__ == "__main__":
    main()
