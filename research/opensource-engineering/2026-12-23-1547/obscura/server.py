#!/usr/bin/env python3
"""Synthetic corpus server, 127.0.0.1 only. /data.json, /slow (sleeps N sec), /hits (request log count), /submit (POST)."""
import http.server, json, sys, time, os, threading
ROOT = os.path.join(os.path.dirname(os.path.abspath(__file__)), "corpus")
HITS = []
class H(http.server.SimpleHTTPRequestHandler):
    def __init__(self, *a, **k): super().__init__(*a, directory=ROOT, **k)
    def log_message(self, *a): pass
    def do_GET(self):
        HITS.append(self.path)
        if self.path.startswith("/data.json"):
            b = json.dumps({"orders":[{"id":"A1","total":10.5},{"id":"B2","total":20},{"id":"C3","total":7.25}]}).encode()
            self.send_response(200); self.send_header("Content-Type","application/json"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b); return
        if self.path.startswith("/slow"):
            time.sleep(float(self.path.split("=")[-1]) if "=" in self.path else 5)
            b=b"<html><body>slow</body></html>"; self.send_response(200); self.send_header("Content-Type","text/html"); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b); return
        if self.path.startswith("/hits"):
            b=json.dumps(HITS).encode(); self.send_response(200); self.send_header("Content-Length",str(len(b))); self.end_headers(); self.wfile.write(b); return
        return super().do_GET()
    def do_POST(self):
        HITS.append("POST "+self.path); b=b"ok"; self.send_response(200); self.send_header("Content-Length","2"); self.end_headers(); self.wfile.write(b)
if __name__ == "__main__":
    port = int(sys.argv[1]) if len(sys.argv) > 1 else 18080
    http.server.ThreadingHTTPServer(("127.0.0.1", port), H).serve_forever()
