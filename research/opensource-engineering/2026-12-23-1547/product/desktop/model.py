"""A scripted stand-in for the model server: answers POST /api/chat with the next scripted reply (optionally delayed), and
counts every call. No model exists here. usage: model.py PORT SCRIPT.json LOG.jsonl"""
import json, sys, threading, time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

port, script_path, log_path = int(sys.argv[1]), sys.argv[2], sys.argv[3]
lock = threading.Lock()
replies = json.load(open(script_path))


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_POST(self):
        body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
        with lock:
            item = replies.pop(0) if replies else {"text": "unscripted"}
            with open(log_path, "a") as f:
                f.write(json.dumps({"t": time.time(), "messages": len(body.get("messages", [])), "scripted": item["text"][:80]}) + "\n")
        time.sleep(item.get("delay", 0))
        out = json.dumps({"message": {"role": "assistant", "content": item["text"]}, "done": True}).encode()
        try:
            self.send_response(200)
            self.send_header("Content-Length", str(len(out)))
            self.end_headers()
            self.wfile.write(out)
        except OSError:
            pass


ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
