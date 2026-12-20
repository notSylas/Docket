"""Replays a recorded conversation through the REAL gateway (its HTTP server, routing, working state, filtering) with no model
generation: the language model is replaced by the capability it actually chose in the recording, and the daemon by a stub that
records what it was sent and returns the recorded evidence. Shows, turn by turn, where the request diverges from what was said.

  python tools/replay_session.py tests/fixtures/founder_session.json [-v]
"""
import json, pathlib, socketserver, sys, tempfile, threading
from http.server import BaseHTTPRequestHandler

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from kivon import common, gateway, intent
from kivon.cli import ask
from kivon.conversations import Store

common.CONFIG["model"]["ollama_url"] = "http://127.0.0.1:9"      # nothing listens: a generation cannot happen by accident
PREFIX_HISTORY = 6


class Daemon(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.0"

    def log_message(self, *_):
        pass

    def _send(self, body):
        data = json.dumps(body).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_GET(self):
        names = self.server.library
        self._send({"total": len(names), "documents": [{"name": n, "status": "ready", "indexed_at": "t", "source_id": "s"} for n in names]})

    def do_POST(self):
        req = json.loads(self.rfile.read(int(self.headers.get("Content-Length") or 0)) or b"{}")
        self.server.asked.append(req)
        self._send(self.server.reply(req))


def run(fixture: dict, decisions=None, engine=None):
    """-> one row per turn: {said, route, by, sent, history, answer, chat_messages}."""
    tmp = pathlib.Path(tempfile.mkdtemp())
    decisions = {**{int(k): v for k, v in fixture.get("assumed_model_decisions", {}).items()}, **(decisions or {})}
    turns = fixture["turns"]
    now = {"i": 0, "chat": None}

    class U(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True

    daemon = U(str(tmp / "d.sock"), Daemon)
    daemon.library, daemon.asked = fixture["library"], []

    def reply(req):
        turn = turns[now["i"]]
        if engine:
            return engine(now["i"], req, turns)
        return {"answer": turn["answer"], "abstained": turn["abstained"], "citations": turn["citations"]}

    daemon.reply = reply
    threading.Thread(target=daemon.serve_forever, daemon=True).start()

    def understood(messages, schema=None, cancel=None, num_predict=600):
        said = json.loads(messages[-1]["content"])["current_turn"]
        cap = (decisions or {}).get(now["i"]) or {"chat": "chat", "inventory": "inventory"}.get(turns[now["i"]]["route"], "documents")
        return json.dumps({"capability": cap, "turn_type": "new", "operation": "", "location": "", "date_expression": "", "period": "",
                           "negations": [], "unresolved": [], "public_search_query": said})

    def chat(messages, schema=None, cancel=None, num_predict=600):
        now["chat"] = {"messages": messages, "num_predict": num_predict}
        return turns[now["i"]]["answer"] or "(chat reply)"

    old = intent.understand.__defaults__, gateway.llm
    intent.understand.__defaults__ = old[0][:-1] + (understood,)
    gateway.llm = chat
    assistant = gateway.Assistant(str(tmp / "d.sock"), "private", store=Store(tmp / "conv"))
    server = gateway.Server(tmp / "g.sock", assistant, tmp / "routes.jsonl")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    rows, history = [], []
    try:
        for i, turn in enumerate(turns):
            now["i"], now["chat"], before = i, None, len(daemon.asked)
            out = ask(str(tmp / "g.sock"), turn["said"], history[-PREFIX_HISTORY:])
            assert (tmp / "routes.jsonl").is_file(), out
            route = json.loads((tmp / "routes.jsonl").read_text().splitlines()[-1])
            sent = daemon.asked[before] if len(daemon.asked) > before else None
            rows.append({"said": turn["said"], "route": route["route"], "by": route["decided_by"], "sent": sent and sent["question"],
                         "history": [h["question"] for h in (sent or {}).get("history", [])], "answer": out.get("answer", ""),
                         "chat": now["chat"]})
            history.append({"question": turn["said"], "answer": out.get("answer", "")[:600]})
    finally:
        server.shutdown(), daemon.shutdown()
        intent.understand.__defaults__, gateway.llm = old
    return rows


if __name__ == "__main__":
    fixture = json.loads(pathlib.Path(sys.argv[1]).read_text())
    for i, r in enumerate(run(fixture)):
        print(f"\n[{i}] {r['said']}\n    -> {r['route']} ({r['by']})" + (f"  SENT: {r['sent']!r}" if r["sent"] and r["sent"] != r["said"] else ""))
        if r["sent"] and "-v" in sys.argv:
            print("    history:", r["history"])
        if r["route"] != "documents":
            print("    ", r["answer"].replace("\n", " / ")[:300])
        if r["chat"]:
            print(f"     chat: num_predict={r['chat']['num_predict']} messages={len(r['chat']['messages'])}")
