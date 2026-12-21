"""Send a list of turns through the kernel into one conversation and record every reply in full.
  python replay.py SOCKET TURNS.json OUT.jsonl      (TURNS: ["text", ...] or the founder fixture)
Stops at the first budget_exhausted turn: what was not run is reported as not run, never as passing."""
import http.client, json, socket, sys, time


class U(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("kernel", timeout=200)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(200)
        self.sock.connect(self.path)


def call(path, method, url, body=None):
    c = U(path)
    c.request(method, url, json.dumps(body) if body is not None else None, {"Content-Type": "application/json"} if body is not None else {})
    return json.loads(c.getresponse().read())


def main():
    sock, turns, out = sys.argv[1:4]
    data = json.load(open(turns))
    said = [t["said"] for t in data["turns"]] if isinstance(data, dict) else data
    conv = call(sock, "POST", "/v1/kernel/conversations")["current"]
    with open(out, "w") as f:
        for i, text in enumerate(said):
            body = text if isinstance(text, dict) else {"utterance": text}
            t0 = time.time()
            r = call(sock, "POST", "/v1/kernel/turns", {"conversation_id": conv, **body})
            r["wall_ms"] = round((time.time() - t0) * 1000)
            f.write(json.dumps(r) + "\n")
            f.flush()
            t = r.get("turn", {})
            a = t.get("action") or {}
            print(f"{i:2} [{r['wall_ms']:6}ms g={r.get('model_calls')}] {body['utterance'][:70]!r}\n     {t.get('status')}/{t.get('grounding')}/{a.get('tool', '-')}"
                  f" q={((a.get('args') or {}).get('question') or {}).get('value', '')[:70]!r}\n     {' '.join((t.get('answer') or str(r.get('error'))).split())[:260]}")
            for n in t.get("notes", []):
                print(f"     note: {n}")
            if t.get("status") == "budget_exhausted":
                print(f"BUDGET: turns {i}..{len(said) - 1} were not run")
                break


if __name__ == "__main__":
    main()
