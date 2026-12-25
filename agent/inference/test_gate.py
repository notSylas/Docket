"""python3 -m unittest app/inference/test_gate.py  (no model: a stand-in llama.cpp that never finishes on request)"""
import http.client, json, os, pathlib, socket, subprocess, sys, tempfile, threading, time, unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
dropped = threading.Event()


class Slow(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        if body["messages"][-1]["content"] == "hang":
            self.connection.settimeout(10)
            try:
                if not self.connection.recv(1):
                    dropped.set()
            except OSError:
                pass
            return
        out = json.dumps({"model": "m", "choices": [{"message": {"content": "ok"}, "finish_reason": "stop"}]}).encode()
        self.send_response(200)
        self.send_header("Content-Length", str(len(out)))
        self.end_headers()
        self.wfile.write(out)


def free():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


class Gate(unittest.TestCase):
    def setUp(self):
        self.model = ThreadingHTTPServer(("127.0.0.1", 0), Slow)
        threading.Thread(target=self.model.serve_forever, daemon=True).start()
        self.dir = tempfile.TemporaryDirectory()
        self.port = free()
        env = dict(os.environ, DOCKET_GATE_CAPS='{"t": 2}', DOCKET_LLAMACPP_PORT=str(self.model.server_port))
        self.ledger = pathlib.Path(self.dir.name, "ledger.jsonl")
        self.gate = subprocess.Popen([sys.executable, str(HERE / "gate.py"), str(self.port), str(self.ledger), self.dir.name + "/capture.jsonl"], env=env)
        for _ in range(50):
            try:
                self.post("/__mode", {"real": True, "category": "t", "backend": "llamacpp"})
                break
            except OSError:
                time.sleep(0.1)

    def tearDown(self):
        self.gate.kill()
        self.gate.wait()
        self.model.shutdown()
        self.model.server_close()
        self.dir.cleanup()

    def post(self, path, body):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", path, json.dumps(body))
        r = c.getresponse()
        return r.status, json.loads(r.read())

    def ask(self, text):
        return {"model": "m", "messages": [{"role": "user", "content": text}]}

    def test_a_caller_that_hangs_up_cancels_upstream_and_the_allowance_counts_it(self):
        c = http.client.HTTPConnection("127.0.0.1", self.port, timeout=10)
        c.request("POST", "/api/chat", json.dumps(self.ask("hang")))
        time.sleep(0.3)
        began = time.time()
        c.close()
        self.assertTrue(dropped.wait(2), "the upstream request was left open")
        self.assertLess(time.time() - began, 1)
        self.assertEqual(self.post("/api/chat", self.ask("hi"))[1]["message"]["content"], "ok")
        self.assertEqual(self.post("/api/chat", self.ask("hi"))[0], 429)
        rows = [json.loads(line) for line in self.ledger.read_text().splitlines()]
        self.assertEqual(sum(r.get("event") == "attempt" for r in rows), 2)
        self.assertEqual(sum(bool(r.get("cancelled")) for r in rows), 1)

    def test_two_gates_on_one_ledger_share_one_allowance(self):
        port = free()
        env = dict(os.environ, DOCKET_GATE_CAPS='{"t": 2}', DOCKET_LLAMACPP_PORT=str(self.model.server_port))
        second = subprocess.Popen([sys.executable, str(HERE / "gate.py"), str(port), str(self.ledger), self.dir.name + "/capture2.jsonl"], env=env)
        self.addCleanup(second.wait)
        self.addCleanup(second.kill)
        mine = self.port
        for _ in range(50):
            try:
                self.port = port
                self.post("/__mode", {"real": True, "category": "t", "backend": "llamacpp"})
                break
            except OSError:
                time.sleep(0.1)
        statuses = []
        for self.port in (mine, port, mine, port):  # the second gate started before the first one spent anything
            statuses.append(self.post("/api/chat", self.ask("hi"))[0])
        self.port = mine
        self.assertEqual(statuses, [200, 200, 429, 429])

    def test_a_picture_goes_inside_the_message_content(self):
        sys.argv = ["gate.py", "0", os.devnull, os.devnull]
        source = (HERE / "gate.py").read_text()
        ns = {}
        exec(source[source.index("def with_images"):source.index("def to_openai")], ns)
        got = ns["with_images"]([{"role": "system", "content": "s"}, {"role": "user", "content": "what is it", "images": ["QUJD"]}])
        self.assertEqual(got[0], {"role": "system", "content": "s"})
        self.assertEqual([p["type"] for p in got[1]["content"]], ["text", "image_url"])
        self.assertEqual(got[1]["content"][1]["image_url"]["url"], "data:image/png;base64,QUJD")


if __name__ == "__main__":
    unittest.main()
