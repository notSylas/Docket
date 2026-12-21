"""How long does a second request wait while a first one is in progress? Real gateway server, stub daemon that takes 3 s,
no model."""
import json, pathlib, socket, socketserver, sys, tempfile, threading, time

ROOT = pathlib.Path(__file__).resolve().parents[2] / "voice-rd"
sys.path[:0] = [str(ROOT), str(ROOT / "tools")]
import replay_session as replay
from kivon import gateway
from kivon.conversations import Store
from kivon.router import Route

SLOW = 3.0


class Daemon(replay.Daemon):
    def do_POST(self):
        self.rfile.read(int(self.headers.get("Content-Length") or 0))
        time.sleep(SLOW)
        self._send({"answer": "done", "abstained": False, "citations": []})


def call(sock, method, path, body=b""):
    s = socket.socket(socket.AF_UNIX)
    s.connect(sock)
    s.sendall(f"{method} {path} HTTP/1.0\r\nContent-Type: application/json\r\nContent-Length: {len(body)}\r\n\r\n".encode() + body)
    out = b""
    while c := s.recv(65536):
        out += c
    return out


def main():
    tmp = pathlib.Path(tempfile.mkdtemp())

    class U(socketserver.ThreadingMixIn, socketserver.UnixStreamServer):
        daemon_threads = True
    d = U(str(tmp / "d.sock"), Daemon)
    d.library, d.asked = ["A.pdf"], []
    threading.Thread(target=d.serve_forever, daemon=True).start()
    a = gateway.Assistant(str(tmp / "d.sock"), "private", store=Store(tmp / "conv"))
    a.understood = lambda q, cancel: Route("documents" if "rent" in q else "control", q, {"do": "cancel"}, "stub")
    server = gateway.Server(tmp / "g.sock", a, tmp / "routes.jsonl")
    threading.Thread(target=server.serve_forever, daemon=True).start()
    ask = lambda q: json.dumps({"question": q}).encode()
    for label, method, path, body in [("a 'stop' request", "POST", "/v1/ask", ask("stop")),
                                      ("listing conversations", "GET", "/v1/kivon/conversations", b""),
                                      ("reporting what was spoken", "POST", "/v1/kivon/spoken", json.dumps({"spoken": ["x"]}).encode()),
                                      ("status (relayed)", "GET", "/v1/status", b"")]:
        first = threading.Thread(target=call, args=(str(tmp / "g.sock"), "POST", "/v1/ask", ask("what is the rent")))
        first.start()
        time.sleep(0.3)
        t = time.monotonic()
        call(str(tmp / "g.sock"), method, path, body)
        print(f"{label:28} waited {time.monotonic() - t:.2f}s while a {SLOW:.0f}s document question was in progress")
        first.join()


main()
