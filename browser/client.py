"""Talk to the adapter the way the kernel does. Used by the tests; also a manual probe."""

import json
import os
import subprocess

HERE = os.path.dirname(os.path.abspath(__file__))


class Adapter:
    def __init__(self, session, *options):
        self.session, self.n = str(session), 0
        self.proc = subprocess.Popen([os.path.join(HERE, "sandbox.sh"), self.session, *options],
                                     stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True)
        ready = self.read()
        assert ready.get("ready"), ready

    def read(self):
        line = self.proc.stdout.readline()
        assert line, f"the adapter ended (exit {self.proc.poll()})"
        return json.loads(line)

    def send(self, op, **args):
        self.n += 1
        self.proc.stdin.write(json.dumps({"id": self.n, "op": op, "args": args}) + "\n")
        self.proc.stdin.flush()
        return self.n

    def cancel(self, target):
        self.proc.stdin.write(json.dumps({"op": "cancel", "target": target}) + "\n")
        self.proc.stdin.flush()

    def __call__(self, op, **args):
        rid = self.send(op, **args)
        while True:
            reply = self.read()
            if reply.get("id") == rid:
                return reply

    def events(self):
        try:
            with open(os.path.join(self.session, "events.jsonl")) as f:
                return [json.loads(line) for line in f]
        except FileNotFoundError:
            return []

    def stop(self):
        self.proc.stdin.close()
        self.proc.stdout.close()
        try:
            self.proc.wait(timeout=15)
        except subprocess.TimeoutExpired:
            self.proc.kill()
